"""The fetch method: one page through Firecrawl, with screenshot and the Visual Selector's map of elements."""
import asyncio

from changedetectionio.plugin_api import Fetcher, Non200ErrorCodeReceived
from loguru import logger

from . import client, usage


class fetcher(Fetcher):
    fetcher_description = 'Firecrawl - for sites that block other browsers'
    supports_screenshots = True
    supports_xpath_element_data = True
    # Firecrawl has no session to click through, see the README
    supports_browser_steps = False

    def __init__(self, proxy_override=None, custom_browser_connection_url=None, **kwargs):
        # proxy_override is ignored: Firecrawl fetches through its own network (FIRECRAWL_COUNTRY, FIRECRAWL_PROXY)
        super().__init__(**kwargs)

    async def run(self, fetch_favicon=True, current_include_filters=None, empty_pages_are_a_change=False, ignore_status_codes=False,
                  is_binary=False, request_body=None, request_headers=None, request_method=None, timeout=None, url=None, watch_uuid=None,
                  **kwargs):
        if request_method and str(request_method).upper() != 'GET':
            logger.warning(f'Firecrawl only does GET, the {request_method} of watch {watch_uuid} is sent as GET')
        # requests is blocking, keep it off the event loop
        await asyncio.get_event_loop().run_in_executor(
            None, lambda: self._fetch(url, timeout, request_headers, current_include_filters, ignore_status_codes, empty_pages_are_a_change,
                                      watch_uuid))

    def _fetch(self, url, timeout, request_headers, include_filters, ignore_status_codes, empty_pages_are_a_change, watch_uuid):
        from changedetectionio.content_fetchers import INSTOCK_DATA_JS, SCREENSHOT_MAX_TOTAL_HEIGHT, XPATH_ELEMENT_JS, visualselector_xpath_selectors
        from changedetectionio.content_fetchers.exceptions import EmptyReply

        from . import plugin

        body = client.build_scrape_request(
            url, timeout_seconds=timeout, request_headers=request_headers, include_filters=include_filters, xpath_js=XPATH_ELEMENT_JS,
            instock_js=INSTOCK_DATA_JS, xpath_selectors=visualselector_xpath_selectors, max_height=SCREENSHOT_MAX_TOTAL_HEIGHT,
            extra_wait_ms=int((self.render_extract_delay or 0) * 1000), product=plugin.use_product_data())
        try:
            data = client.scrape(body)
        except client.FirecrawlOutOfChecks as e:
            usage.note_out_of_checks(e.manage_url)
            plugin.took_over_done(watch_uuid, got_the_page=False)
            raise
        except Exception:
            plugin.took_over_done(watch_uuid, got_the_page=False)
            raise
        page = client.read_scrape(data)

        usage.note_spent(page['credits_used'])
        try:
            usage.record(plugin.datastore.datastore_path if plugin.datastore else None, watch_uuid, page['credits_used'], page['status_code'])
        except OSError as e:
            logger.warning(f'Firecrawl usage log not written: {e}')
        # Now and then, so the sidebar and the overview page know what is left without asking themselves
        usage.refresh(max_age=usage.REFRESH_AFTER_CHECK_SECONDS)

        screenshot = client.download_screenshot(page['screenshot_url'])
        status_code = page['status_code']
        # Took over from a fetch method that was refused: with the page in hand the watch is switched for good
        # fallback_from: core sets it on a fetcher that retries what another one failed at
        plugin.took_over_done(watch_uuid, got_the_page=bool(getattr(self, 'fallback_from', None)) and status_code == 200 and bool(page['html'].strip()))
        # The site's own answer, the same as the other fetchers
        if status_code != 200 and not ignore_status_codes:
            raise Non200ErrorCodeReceived(url=url, status_code=status_code, screenshot=screenshot, xpath_data=page['xpath_data'],
                                          page_html=page['html'])
        if not page['html'].strip() and not empty_pages_are_a_change:
            raise EmptyReply(url=url, status_code=status_code, screenshot=screenshot)

        # What a fetcher must set for the processor
        self.status_code = status_code
        # Firecrawl's own reading of the product, for when the page says no price itself (plugin.py gives it on)
        self.product = page['product']
        self.headers = {'content-type': page['content_type']}
        self.content = page['html']
        self.raw_content = page['html'].encode('utf-8')
        self.screenshot = screenshot
        self.xpath_data = page['xpath_data']
        self.instock_data = page['instock_data']

    async def quit(self, watch=None):
        pass

    def get_error(self):
        return self.error

    def get_last_status_code(self):
        return self.status_code

    def screenshot_step(self, step_n):
        return None

    def is_ready(self):
        return True
