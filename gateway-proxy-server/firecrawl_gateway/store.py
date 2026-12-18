"""The gateway's database: a ledger.

    clients            every billing key that was ever added or seen. Short rows, the only table that holds names
    credit_grants      checks that were given: one row each time, never changed. Each has a day it runs out
    credit_usages      checks that were spent: one row for each grant that a scrape took from, never changed
    cancelled_grants   a grant that was taken back (a refund, a chargeback): one row, the grant itself stays
    fetch_error_log    every fetch that did not end with a page

What a client has left is always worked out: for each of its grants that has not run out and was not cancelled,
what was given minus what was spent from it. Nothing holds a balance that could be wrong, a correction is a new row.

Every grant has a reference that is unique for its client: "free:2027-01", "plan:2027-01", or for a top-up the id
of the payment that bought it. The database refuses the same reference twice, so two requests at the same moment,
or a payment notification that arrives twice, cannot give checks twice.

Checks are spent from the grant that runs out first, so nothing runs out that could have been used. That is also
how they roll over: a grant that lasts two months is still there next month, after that month's own were used.

Built to get tall: usages is by far the biggest table, and a few clients write most of it. So its rows are numbers
only (a client is its id, never its name again), every reference between tables is a real foreign key that the
database enforces (ON DELETE RESTRICT: nothing that the books rest on can be deleted), and each question the gateway
asks on a request is answered from one index:

    a client's open grants          credit_grants (client_id, expires_at)
    what was spent from a grant     credit_usages (grant_id, credits): the sum is read from the index alone
    a client's usage in a period    credit_usages (client_id, at, credits)
    usage per day, all clients      credit_usages (at)

MySQL (InnoDB) in production (FIRECRAWL_GATEWAY_DATABASE_URL=mysql+pymysql://user:password@host/database), the tests also
use SQLite with its foreign keys switched on. The tables are made at startup when they are not there.
"""
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    delete,
    event,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

metadata = MetaData()
_id = BigInteger().with_variant(Integer, 'sqlite')
COMMENT_LENGTH = 80
_mysql = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4'}


def _client_fk():
    return Column('client_id', _id, ForeignKey('firecrawl_gateway_clients.id', ondelete='RESTRICT', onupdate='RESTRICT'), nullable=False)


clients = Table(
    'firecrawl_gateway_clients', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    Column('name', String(190), nullable=False, unique=True),
    # Added by the admin API or the dashboard. Not added: only seen (a signed key that used free checks), or removed.
    # The row stays either way, the ledger points at it
    Column('added', Boolean, nullable=False, default=False),
    # What it is given for every month, as a "plan" grant
    Column('monthly_checks', Integer, nullable=False, default=0),
    # Where this client gets more checks, sent back with its usage and when it has run out
    Column('manage_url', String(1024), nullable=True),
    # Cut off: its key is refused, also for free checks
    Column('disabled', Boolean, nullable=False, default=False),
    # Since when it has monthly checks without a break: made, turned on again, or raised from 0. No monthly
    # checks are given for the months before it, so nothing rolls over from a time that was not paid for
    Column('plan_since', DateTime, nullable=False),
    Column('created_at', DateTime, nullable=False),
    Column('updated_at', DateTime, nullable=False),
    **_mysql,
)

grants = Table(
    'firecrawl_gateway_credit_grants', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    _client_fk(),
    Column('amount', Integer, nullable=False),
    # free, plan, topup, adjustment
    Column('source', String(32), nullable=False),
    Column('reference', String(190), nullable=False),
    # The month it was given for, "2027-01"
    Column('period', String(7), nullable=False),
    # From this moment on it cannot be spent. Empty: never runs out
    Column('expires_at', DateTime, nullable=True),
    Column('comment', String(COMMENT_LENGTH), nullable=True),
    Column('created_at', DateTime, nullable=False),
    UniqueConstraint('client_id', 'reference', name='firecrawl_gateway_credit_grants_once'),
    Index('firecrawl_gateway_credit_grants_open', 'client_id', 'expires_at'),
    **_mysql,
)

usages = Table(
    'firecrawl_gateway_credit_usages', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    _client_fk(),
    # The grant it was taken from. Empty: there was none left (a page that cost more than was left)
    Column('grant_id', _id, ForeignKey('firecrawl_gateway_credit_grants.id', ondelete='RESTRICT', onupdate='RESTRICT'), nullable=True),
    # The same for the rows of one scrape, when it took from more than one grant
    Column('scrape', String(32), nullable=False),
    Column('at', DateTime, nullable=False),
    Column('credits', Integer, nullable=False),
    # What the site itself answered, and how long the fetching API took
    Column('target_status', Integer, nullable=True),
    Column('duration_ms', Integer, nullable=True),
    Column('comment', String(COMMENT_LENGTH), nullable=True),
    Index('firecrawl_gateway_credit_usages_spent', 'grant_id', 'credits'),
    Index('firecrawl_gateway_credit_usages_client', 'client_id', 'at', 'credits'),
    Index('firecrawl_gateway_credit_usages_at', 'at'),
    **_mysql,
)

cancelled = Table(
    'firecrawl_gateway_cancelled_grants', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    # Once: a grant is cancelled or it is not
    Column('grant_id', _id, ForeignKey('firecrawl_gateway_credit_grants.id', ondelete='RESTRICT', onupdate='RESTRICT'), nullable=False, unique=True),
    _client_fk(),
    Column('at', DateTime, nullable=False),
    # What was left of the grant at that moment and so was taken back. What had been spent stays spent
    Column('credits', Integer, nullable=False),
    Column('comment', String(COMMENT_LENGTH), nullable=True),
    Index('firecrawl_gateway_cancelled_grants_client', 'client_id', 'at'),
    **_mysql,
)

# A page that was fetched and paid for again within a few minutes of the last time: what a cache would have saved.
# Only the repeats are written, not every fetch, so this stays short
repeat_fetches = Table(
    'firecrawl_gateway_repeat_fetch_log', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    Column('at', DateTime, nullable=False),
    _client_fk(),
    Column('url', String(512), nullable=False),
    Column('seconds_since', Integer, nullable=False),
    Column('credits', Integer, nullable=False),
    # False: the fetch before it was another client's
    Column('same_client', Boolean, nullable=False, default=True),
    Index('firecrawl_gateway_repeat_fetch_log_at', 'at'),
    **_mysql,
)

# Every fetch that did not end with a page: what happened, for whom, and whether it may have cost a credit anyway
fetch_errors = Table(
    'firecrawl_gateway_fetch_error_log', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    Column('at', DateTime, nullable=False),
    _client_fk(),
    # timeout, unreachable, gateway_refused, upstream_error, not_json
    Column('kind', String(32), nullable=False),
    Column('provider', String(32), nullable=False),
    Column('url', String(512), nullable=True),
    # What the fetching API answered, when it answered
    Column('upstream_status', Integer, nullable=True),
    Column('duration_ms', Integer, nullable=True),
    # The request was sent and no answer came: the API may have fetched the page and charged for it, the client
    # was not charged. These are the rows to hold against the API's own usage
    Column('maybe_charged', Boolean, nullable=False, default=False),
    Column('message', String(500), nullable=True),
    Index('firecrawl_gateway_fetch_error_log_at', 'at'),
    Index('firecrawl_gateway_fetch_error_log_client', 'client_id', 'at'),
    **_mysql,
)


def utcnow():
    """Naive UTC, what the DateTime columns hold."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def period_of(moment):
    return moment.strftime('%Y-%m')


def add_months(month_start, months):
    index = month_start.year * 12 + month_start.month - 1 + months
    return month_start.replace(year=index // 12, month=index % 12 + 1)


def month_of(moment):
    """(first second of the month of `moment`, first second of the next month)"""
    start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return start, add_months(start, 1)


def short(comment):
    return str(comment)[:COMMENT_LENGTH] if comment else None


class Store:
    def __init__(self, database_url):
        options = {'pool_pre_ping': True}
        if database_url.startswith('sqlite'):
            # One process, many threads
            options['connect_args'] = {'check_same_thread': False}
        else:
            # MySQL closes connections that were idle for long
            options['pool_recycle'] = 1800
        self.engine = create_engine(database_url, **options)
        if self.engine.dialect.name == 'sqlite':
            # SQLite only enforces foreign keys when asked to, on every connection
            @event.listens_for(self.engine, 'connect')
            def _foreign_keys_on(connection, _record):
                connection.execute('PRAGMA foreign_keys=ON')
        metadata.create_all(self.engine)
        self._errors_pruned = None
        self._repeats_pruned = None
        # name -> id. Ids never change and rows are never deleted, so this is always right
        self._ids = {}
        self._ids_lock = threading.Lock()

    def ping(self):
        with self.engine.connect() as connection:
            connection.execute(select(1))

    # Clients

    def client_id(self, name, make=True):
        """The id of a billing key's row. A name that was never seen gets a row (not added) when `make`."""
        known = self._ids.get(name)
        if known:
            return known
        with self._ids_lock:
            with self.engine.connect() as connection:
                found = connection.execute(select(clients.c.id).where(clients.c.name == name)).scalar()
            if not found and make:
                now = utcnow()
                try:
                    with self.engine.begin() as connection:
                        found = connection.execute(insert(clients).values(
                            name=name, added=False, monthly_checks=0, disabled=False, plan_since=now, created_at=now, updated_at=now)).inserted_primary_key[0]
                except IntegrityError:
                    with self.engine.connect() as connection:
                        found = connection.execute(select(clients.c.id).where(clients.c.name == name)).scalar()
            if found:
                self._ids[name] = found
            return found

    def get_client(self, name):
        """A client that was added. Not one that was only seen or was removed."""
        with self.engine.connect() as connection:
            row = connection.execute(select(clients).where(clients.c.name == name, clients.c.added.is_(True))).mappings().first()
        return dict(row) if row else None

    def put_client(self, name, monthly_checks, manage_url=None, disabled=False):
        """Add the client, or set what it is given every month, its link and whether it is turned off."""
        now = utcnow()
        client_id = self.client_id(name)
        with self.engine.begin() as connection:
            was = connection.execute(select(clients).where(clients.c.id == client_id)).mappings().one()
            values = {'added': True, 'monthly_checks': monthly_checks, 'manage_url': manage_url, 'disabled': disabled, 'updated_at': now}
            if not was['added'] or (was['disabled'] and not disabled) or (not was['monthly_checks'] and monthly_checks):
                values['plan_since'] = now
            connection.execute(update(clients).where(clients.c.id == client_id).values(**values))
        return self.get_client(name)

    def delete_client(self, name):
        """The client is no longer one. Its row, grants and usages stay: they are the record of what was given
        and spent, and what it was given this month cannot be given again by adding it again."""
        with self.engine.begin() as connection:
            return bool(connection.execute(update(clients).where(clients.c.name == name, clients.c.added.is_(True)).values(
                added=False, monthly_checks=0, manage_url=None, disabled=False, updated_at=utcnow())).rowcount)

    def list_clients(self):
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(select(clients).where(clients.c.added.is_(True)).order_by(clients.c.name)).mappings()]

    # Grants

    def grant(self, name, amount, source, reference, period, expires_at=None, comment=None):
        """Give `amount` checks once. True when this gave them, False when this reference was already used for
        this client: then nothing changes, whatever the amount."""
        client_id = self.client_id(name)
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(grants).values(client_id=client_id, amount=amount, source=source, reference=reference, period=period,
                                                         expires_at=expires_at, comment=short(comment), created_at=utcnow()))
            return True
        except IntegrityError:
            return False

    def get_grant(self, name, reference):
        client_id = self.client_id(name, make=False)
        if not client_id:
            return None
        with self.engine.connect() as connection:
            row = connection.execute(select(grants).where(grants.c.client_id == client_id, grants.c.reference == reference)).mappings().first()
        return dict(row) if row else None

    def ensure_grants(self, name, now, free_checks=0, monthly_checks=0, since=None, paid_months=1):
        """What a client is given without anybody doing anything, given the first time it is needed. Asking again
        gives nothing more.

        The free checks of this month, gone when the month is.
        The client's monthly checks, for this month and for each earlier month that can still be spent (a month in
        which the client fetched nothing rolls over too), not for months before `since` (the client's plan_since).
        """
        this_month, _ = month_of(now)
        paid_months = max(1, paid_months)
        wanted = []
        if free_checks > 0:
            wanted.append((f'free:{period_of(this_month)}', free_checks, 'free', this_month, add_months(this_month, 1)))
        if monthly_checks > 0:
            first, _ = month_of(since or now)
            for back in range(paid_months):
                month = add_months(this_month, -back)
                if month >= first:
                    wanted.append((f'plan:{period_of(month)}', monthly_checks, 'plan', month, add_months(month, paid_months)))
        if not wanted:
            return
        client_id = self.client_id(name)
        with self.engine.connect() as connection:
            there = {r for (r,) in connection.execute(select(grants.c.reference).where(
                grants.c.client_id == client_id, grants.c.reference.in_([w[0] for w in wanted])))}
        for reference, amount, source, month, expires_at in wanted:
            if reference not in there:
                self.grant(name, amount, source, reference, period_of(month), expires_at)

    def raise_plan_of_month(self, name, now, monthly_checks, paid_months=1):
        """The client's monthly checks were raised after this month's were given: the difference is given now.
        Lowered: nothing is taken back, the next month is the first with the lower number."""
        this_month, _ = month_of(now)
        period = period_of(this_month)
        if not self.get_grant(name, f'plan:{period}'):
            return
        client_id = self.client_id(name)
        with self.engine.connect() as connection:
            given = connection.execute(select(func.coalesce(func.sum(grants.c.amount), 0)).where(
                grants.c.client_id == client_id, grants.c.period == period, grants.c.source == 'plan')).scalar()
        more = monthly_checks - int(given or 0)
        if more > 0:
            # The same raise sent twice at the same moment is the same reference: given once
            self.grant(name, more, 'plan', f'plan:{period}:to:{monthly_checks}', period, add_months(this_month, max(1, paid_months)),
                       comment=f'monthly checks raised to {monthly_checks}')

    def _open_grants(self, connection, now, client_id=None):
        """Grants that can still be spent from, the one that runs out first is first, each with what is left of it
        and its client's name. Two reads, each from an index: the grants, then what was spent from just those."""
        query = (select(grants, clients.c.name.label('client'))
                 .join(clients, clients.c.id == grants.c.client_id)
                 .outerjoin(cancelled, cancelled.c.grant_id == grants.c.id)
                 .where(cancelled.c.id.is_(None), or_(grants.c.expires_at.is_(None), grants.c.expires_at > now)))
        if client_id is not None:
            query = query.where(grants.c.client_id == client_id)
        rows = [dict(row) for row in connection.execute(query).mappings()]
        spent = {}
        ids = [row['id'] for row in rows]
        for start in range(0, len(ids), 500):
            spent.update({grant_id: int(total) for grant_id, total in connection.execute(
                select(usages.c.grant_id, func.sum(usages.c.credits)).where(usages.c.grant_id.in_(ids[start:start + 500])).group_by(usages.c.grant_id))})
        for row in rows:
            row['spent'] = spent.get(row['id'], 0)
            row['left'] = row['amount'] - row['spent']
        # Sorted here, the same on every database: no end date is last
        rows.sort(key=lambda r: (r['expires_at'] is None, r['expires_at'] or now, r['id']))
        return rows

    def open_grants(self, name, now):
        client_id = self.client_id(name, make=False)
        if not client_id:
            return []
        with self.engine.connect() as connection:
            return self._open_grants(connection, now, client_id)

    def balance(self, name, now):
        """{'given': what its open grants gave, 'left': what can still be spent}"""
        mine = self.open_grants(name, now)
        return {'given': sum(g['amount'] for g in mine), 'left': sum(max(0, g['left']) for g in mine)}

    def balances(self, now):
        """{client name: {'given', 'left'}} for every client that has an open grant"""
        with self.engine.connect() as connection:
            rows = self._open_grants(connection, now)
        result = {}
        for g in rows:
            mine = result.setdefault(g['client'], {'given': 0, 'left': 0})
            mine['given'] += g['amount']
            mine['left'] += max(0, g['left'])
        return result

    def cancel_grant(self, name, grant_id, now=None, comment=None):
        """Take a grant back (a refund, a chargeback): from now on nothing can be spent from it. What was spent
        from it stays spent. Returns {'credits': what was taken back} the first time, None when the grant is not
        this client's, was already cancelled or had already run out. The grant's own row is not touched."""
        now = now or utcnow()
        mine = next((g for g in self.open_grants(name, now) if g['id'] == grant_id), None)
        if not mine:
            return None
        taken = max(0, mine['left'])
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(cancelled).values(grant_id=grant_id, client_id=mine['client_id'], at=now, credits=taken, comment=short(comment)))
        except IntegrityError:
            return None
        return {'credits': taken, 'grant': mine}

    def cancelled_grants(self, name, limit=50):
        """The newest first, each with its grant's amount, source and reference"""
        client_id = self.client_id(name, make=False)
        if not client_id:
            return []
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(
                select(cancelled, grants.c.amount, grants.c.source, grants.c.reference, grants.c.period)
                .join(grants, grants.c.id == cancelled.c.grant_id)
                .where(cancelled.c.client_id == client_id).order_by(cancelled.c.id.desc()).limit(limit)).mappings()]

    # Usages

    def spend(self, name, credits, now=None, target_status=None, duration_ms=None, comment=None):
        """Write down that `credits` were spent, taken from the grants that run out first. The caller makes sure
        that a client spends one at a time (the gateway's lock). The page was already fetched, so this never
        refuses: what no grant covers is written without a grant."""
        now = now or utcnow()
        credits = max(0, int(credits))
        scrape = uuid.uuid4().hex
        client_id = self.client_id(name)
        rows = []
        with self.engine.begin() as connection:
            todo = credits
            for g in self._open_grants(connection, now, client_id):
                if todo <= 0:
                    break
                take = min(todo, g['left'])
                if take > 0:
                    rows.append({'grant_id': g['id'], 'credits': take})
                    todo -= take
            if todo > 0 or not rows:
                rows.append({'grant_id': None, 'credits': todo})
            for row in rows:
                connection.execute(insert(usages).values(client_id=client_id, scrape=scrape, at=now, target_status=target_status,
                                                         duration_ms=duration_ms, comment=short(comment), **row))

    def used_by_client(self, start, end):
        """{client name: {'credits', 'scrapes'}} between start and end"""
        with self.engine.connect() as connection:
            rows = connection.execute(
                select(clients.c.name, func.coalesce(func.sum(usages.c.credits), 0), func.count(func.distinct(usages.c.scrape)))
                .join(clients, clients.c.id == usages.c.client_id)
                .where(usages.c.at >= start, usages.c.at < end).group_by(clients.c.id, clients.c.name)).all()
        return {name: {'credits': int(credits), 'scrapes': int(scrapes)} for name, credits, scrapes in rows}

    def used_per_day(self, start, end):
        """{'2027-01-31': credits} for the days between start and end that had any"""
        day = func.date(usages.c.at)
        with self.engine.connect() as connection:
            rows = connection.execute(select(day, func.coalesce(func.sum(usages.c.credits), 0)).where(
                usages.c.at >= start, usages.c.at < end).group_by(day)).all()
        # MySQL gives a date, SQLite a string
        return {str(when): int(credits) for when, credits in rows}

    # Pages fetched again

    def log_repeat_fetch(self, name, url, seconds_since, credits, same_client, keep_days=90):
        """Never raises: this is a report, a fetch that was paid for must not fail on it."""
        now = utcnow()
        try:
            client_id = self.client_id(name)
            with self.engine.begin() as connection:
                connection.execute(insert(repeat_fetches).values(
                    at=now, client_id=client_id, url=str(url)[:512], seconds_since=int(seconds_since), credits=int(credits),
                    same_client=bool(same_client)))
                if keep_days and self._repeats_pruned != now.date():
                    self._repeats_pruned = now.date()
                    connection.execute(delete(repeat_fetches).where(repeat_fetches.c.at < now - timedelta(days=keep_days)))
        except Exception:
            logging.getLogger('firecrawl_gateway').exception('The repeat fetch log could not be written')

    def repeat_fetches(self, start, end, limit=15):
        """{'times', 'credits', 'other_client': how many came from another client than the first fetch,
        'urls': the addresses fetched again most, each {'url', 'times', 'credits', 'last'}} between start and end"""
        within = (repeat_fetches.c.at >= start, repeat_fetches.c.at < end)
        times = func.count().label('times')
        with self.engine.connect() as connection:
            total = connection.execute(select(func.count(), func.coalesce(func.sum(repeat_fetches.c.credits), 0)).where(*within)).one()
            other = connection.execute(select(func.count()).where(*within, repeat_fetches.c.same_client == False)).scalar()  # noqa: E712
            urls = connection.execute(
                select(repeat_fetches.c.url, times, func.sum(repeat_fetches.c.credits).label('credits'), func.max(repeat_fetches.c.at).label('last'))
                .where(*within).group_by(repeat_fetches.c.url).order_by(times.desc(), func.max(repeat_fetches.c.at).desc()).limit(limit)).mappings().all()
        return {'times': int(total[0]), 'credits': int(total[1]), 'other_client': int(other or 0),
                'urls': [{'url': u['url'], 'times': int(u['times']), 'credits': int(u['credits'] or 0), 'last': u['last']} for u in urls]}

    # The fetch error log

    def log_fetch_error(self, name, kind, provider='firecrawl', url=None, upstream_status=None, duration_ms=None, maybe_charged=False,
                        message=None, keep_days=90):
        """Never raises: a log that cannot be written must not turn a failed fetch into a crash."""
        now = utcnow()
        try:
            client_id = self.client_id(name)
            with self.engine.begin() as connection:
                connection.execute(insert(fetch_errors).values(
                    at=now, client_id=client_id, kind=kind, provider=provider, url=str(url)[:512] if url else None, upstream_status=upstream_status,
                    duration_ms=duration_ms, maybe_charged=bool(maybe_charged), message=str(message)[:500] if message else None))
                # Once a day the old rows go. A log, not the books: these may be deleted
                if keep_days and self._errors_pruned != now.date():
                    self._errors_pruned = now.date()
                    connection.execute(delete(fetch_errors).where(fetch_errors.c.at < now - timedelta(days=keep_days)))
        except Exception:
            logging.getLogger('firecrawl_gateway').exception('The fetch error log could not be written')

    def fetch_errors(self, limit=50, client=None, maybe_charged=None):
        """The newest first, each with its client's name"""
        query = (select(fetch_errors, clients.c.name.label('client')).join(clients, clients.c.id == fetch_errors.c.client_id)
                 .order_by(fetch_errors.c.id.desc()).limit(limit))
        if client:
            query = query.where(clients.c.name == client)
        if maybe_charged is not None:
            query = query.where(fetch_errors.c.maybe_charged == maybe_charged)
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(query).mappings()]

    def fetch_error_counts(self, start, end):
        """{'by_kind': {kind: how many}, 'maybe_charged': how many} between start and end"""
        with self.engine.connect() as connection:
            rows = connection.execute(select(fetch_errors.c.kind, fetch_errors.c.maybe_charged, func.count()).where(
                fetch_errors.c.at >= start, fetch_errors.c.at < end).group_by(fetch_errors.c.kind, fetch_errors.c.maybe_charged)).all()
        by_kind, maybe = {}, 0
        for kind, charged, count in rows:
            by_kind[kind] = by_kind.get(kind, 0) + int(count)
            maybe += int(count) if charged else 0
        return {'by_kind': by_kind, 'maybe_charged': maybe}
