"""The gateway's database: a ledger.

    clients         who may use the gateway, and what each is given every month
    credit_grants   checks that were given: one row each time, never changed. Each has a day it runs out
    credit_usages   checks that were spent: one row for each grant that a scrape took from, never changed

What a client has left is always worked out: for each of its grants that has not run out, what was given minus
what was spent from it. Nothing holds a balance that could be wrong, and a correction is a new row.

Every grant has a reference that is unique for its client: "free:2027-01", "plan:2027-01", or for a top-up the id
of the payment that bought it. The database refuses the same reference twice, so two requests at the same moment,
or a payment notification that arrives twice, cannot give checks twice.

Checks are spent from the grant that runs out first, so nothing runs out that could have been used. That is also
how they roll over: a grant that lasts two months is still there next month, after that month's own were used.

MySQL in production (GATEWAY_DATABASE_URL=mysql+pymysql://user:password@host/database), anything SQLAlchemy can
talk to works, the tests use SQLite. The tables are made at startup when they are not there.
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import BigInteger, Boolean, Column, DateTime, Index, Integer, MetaData, String, Table, UniqueConstraint, create_engine, delete, func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

metadata = MetaData()
_id = BigInteger().with_variant(Integer, 'sqlite')
COMMENT_LENGTH = 80

clients = Table(
    'firecrawl_gateway_clients', metadata,
    Column('name', String(190), primary_key=True),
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
)

grants = Table(
    'firecrawl_gateway_credit_grants', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    Column('client', String(190), nullable=False),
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
    UniqueConstraint('client', 'reference', name='firecrawl_gateway_credit_grants_once'),
    Index('firecrawl_gateway_credit_grants_client', 'client', 'expires_at'),
)

usages = Table(
    'firecrawl_gateway_credit_usages', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    Column('client', String(190), nullable=False),
    # The grant it was taken from. Empty: there was none left (a page that cost more than was left)
    Column('grant_id', _id, nullable=True),
    # The same for the rows of one scrape, when it took from more than one grant
    Column('scrape', String(32), nullable=False),
    Column('at', DateTime, nullable=False),
    Column('credits', Integer, nullable=False),
    # What the site itself answered, and how long Firecrawl took
    Column('target_status', Integer, nullable=True),
    Column('duration_ms', Integer, nullable=True),
    Column('comment', String(COMMENT_LENGTH), nullable=True),
    Index('firecrawl_gateway_credit_usages_client', 'client', 'at'),
    Index('firecrawl_gateway_credit_usages_grant', 'grant_id'),
    Index('firecrawl_gateway_credit_usages_at', 'at'),
)

# Every fetch that did not end with a page: what happened, for whom, and whether it may have cost a credit anyway
fetch_errors = Table(
    'firecrawl_gateway_fetch_error_log', metadata,
    Column('id', _id, primary_key=True, autoincrement=True),
    Column('at', DateTime, nullable=False),
    Column('client', String(190), nullable=False),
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
    Index('firecrawl_gateway_fetch_error_log_client', 'client', 'at'),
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
        metadata.create_all(self.engine)
        self._errors_pruned = None

    def ping(self):
        with self.engine.connect() as connection:
            connection.execute(select(1))

    # Clients

    def get_client(self, name):
        with self.engine.connect() as connection:
            row = connection.execute(select(clients).where(clients.c.name == name)).mappings().first()
        return dict(row) if row else None

    def put_client(self, name, monthly_checks, manage_url=None, disabled=False):
        """Make the client, or set what it is given every month, its link and whether it is turned off."""
        now = utcnow()
        with self.engine.begin() as connection:
            was = connection.execute(select(clients).where(clients.c.name == name)).mappings().first()
            if was:
                values = {'monthly_checks': monthly_checks, 'manage_url': manage_url, 'disabled': disabled, 'updated_at': now}
                if (was['disabled'] and not disabled) or (not was['monthly_checks'] and monthly_checks):
                    values['plan_since'] = now
                connection.execute(update(clients).where(clients.c.name == name).values(**values))
            else:
                connection.execute(insert(clients).values(name=name, monthly_checks=monthly_checks, manage_url=manage_url,
                                                          disabled=disabled, plan_since=now, created_at=now, updated_at=now))
        return self.get_client(name)

    def delete_client(self, name):
        """The client is gone. Its grants and usages stay, they are the record of what was given and spent."""
        with self.engine.begin() as connection:
            return bool(connection.execute(delete(clients).where(clients.c.name == name)).rowcount)

    def list_clients(self):
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(select(clients).order_by(clients.c.name)).mappings()]

    # Grants

    def grant(self, client, amount, source, reference, period, expires_at=None, comment=None):
        """Give `amount` checks once. True when this gave them, False when this reference was already used for
        this client: then nothing changes, whatever the amount."""
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(grants).values(client=client, amount=amount, source=source, reference=reference, period=period,
                                                         expires_at=expires_at, comment=short(comment), created_at=utcnow()))
            return True
        except IntegrityError:
            return False

    def get_grant(self, client, reference):
        with self.engine.connect() as connection:
            row = connection.execute(select(grants).where(grants.c.client == client, grants.c.reference == reference)).mappings().first()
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
        with self.engine.connect() as connection:
            there = {r for (r,) in connection.execute(select(grants.c.reference).where(
                grants.c.client == name, grants.c.reference.in_([w[0] for w in wanted])))}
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
        with self.engine.connect() as connection:
            given = connection.execute(select(func.coalesce(func.sum(grants.c.amount), 0)).where(
                grants.c.client == name, grants.c.period == period, grants.c.source == 'plan')).scalar()
        more = monthly_checks - int(given or 0)
        if more > 0:
            # The same raise sent twice at the same moment is the same reference: given once
            self.grant(name, more, 'plan', f'plan:{period}:to:{monthly_checks}', period, add_months(this_month, max(1, paid_months)),
                       comment=f'monthly checks raised to {monthly_checks}')

    def _open_grants(self, connection, now, name=None):
        """Grants that can still be spent from, the one that runs out first is first, each with what is left of it."""
        spent = select(usages.c.grant_id, func.sum(usages.c.credits).label('spent')).where(usages.c.grant_id.is_not(None)).group_by(usages.c.grant_id).subquery()
        query = select(grants, func.coalesce(spent.c.spent, 0).label('spent')).outerjoin(spent, spent.c.grant_id == grants.c.id).where(
            or_(grants.c.expires_at.is_(None), grants.c.expires_at > now))
        if name is not None:
            query = query.where(grants.c.client == name)
        rows = [dict(row) for row in connection.execute(query).mappings()]
        for row in rows:
            row['spent'] = int(row['spent'])
            row['left'] = row['amount'] - row['spent']
        # Sorted here, the same on every database: no end date is last
        rows.sort(key=lambda r: (r['expires_at'] is None, r['expires_at'] or now, r['id']))
        return rows

    def open_grants(self, name, now):
        with self.engine.connect() as connection:
            return self._open_grants(connection, now, name)

    def balance(self, name, now):
        """{'given': what its open grants gave, 'left': what can still be spent}"""
        mine = self.open_grants(name, now)
        return {'given': sum(g['amount'] for g in mine), 'left': sum(max(0, g['left']) for g in mine)}

    def balances(self, now):
        """{client: {'given', 'left'}} for every client that has an open grant"""
        with self.engine.connect() as connection:
            rows = self._open_grants(connection, now)
        result = {}
        for g in rows:
            mine = result.setdefault(g['client'], {'given': 0, 'left': 0})
            mine['given'] += g['amount']
            mine['left'] += max(0, g['left'])
        return result

    # Usages

    def spend(self, name, credits, now=None, target_status=None, duration_ms=None, comment=None):
        """Write down that `credits` were spent, taken from the grants that run out first. The caller makes sure
        that a client spends one at a time (the gateway's lock). The page was already fetched, so this never
        refuses: what no grant covers is written without a grant."""
        now = now or utcnow()
        credits = max(0, int(credits))
        scrape = uuid.uuid4().hex
        rows = []
        with self.engine.begin() as connection:
            todo = credits
            for g in self._open_grants(connection, now, name):
                if todo <= 0:
                    break
                take = min(todo, g['left'])
                if take > 0:
                    rows.append({'grant_id': g['id'], 'credits': take})
                    todo -= take
            if todo > 0 or not rows:
                rows.append({'grant_id': None, 'credits': todo})
            for row in rows:
                connection.execute(insert(usages).values(client=name, scrape=scrape, at=now, target_status=target_status,
                                                         duration_ms=duration_ms, comment=short(comment), **row))

    def used_by_client(self, start, end):
        """{client: {'credits', 'scrapes'}} between start and end"""
        with self.engine.connect() as connection:
            rows = connection.execute(select(usages.c.client, func.coalesce(func.sum(usages.c.credits), 0), func.count(func.distinct(usages.c.scrape))).where(
                usages.c.at >= start, usages.c.at < end).group_by(usages.c.client)).all()
        return {client: {'credits': int(credits), 'scrapes': int(scrapes)} for client, credits, scrapes in rows}

    def used_per_day(self, start, end):
        """{'2027-01-31': credits} for the days between start and end that had any"""
        day = func.date(usages.c.at)
        with self.engine.connect() as connection:
            rows = connection.execute(select(day, func.coalesce(func.sum(usages.c.credits), 0)).where(
                usages.c.at >= start, usages.c.at < end).group_by(day)).all()
        # MySQL gives a date, SQLite a string
        return {str(when): int(credits) for when, credits in rows}

    # The fetch error log

    def log_fetch_error(self, client, kind, provider='firecrawl', url=None, upstream_status=None, duration_ms=None, maybe_charged=False,
                        message=None, keep_days=90):
        """Never raises: a log that cannot be written must not turn a failed fetch into a crash."""
        now = utcnow()
        try:
            with self.engine.begin() as connection:
                connection.execute(insert(fetch_errors).values(
                    at=now, client=client, kind=kind, provider=provider, url=str(url)[:512] if url else None, upstream_status=upstream_status,
                    duration_ms=duration_ms, maybe_charged=bool(maybe_charged), message=str(message)[:500] if message else None))
                # Once a day the old rows go
                if keep_days and self._errors_pruned != now.date():
                    self._errors_pruned = now.date()
                    connection.execute(delete(fetch_errors).where(fetch_errors.c.at < now - timedelta(days=keep_days)))
        except Exception:
            logging.getLogger('firecrawl_gateway').exception('The fetch error log could not be written')

    def fetch_errors(self, limit=50, client=None, maybe_charged=None):
        """The newest first"""
        query = select(fetch_errors).order_by(fetch_errors.c.id.desc()).limit(limit)
        if client:
            query = query.where(fetch_errors.c.client == client)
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
