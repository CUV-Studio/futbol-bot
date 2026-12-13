from __future__ import annotations

from datetime import UTC, datetime

import httpx

from bot.sources.rss import RSSReader
from bot.state.models import FeedState

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>Olimpia campeon</title><link>https://www.lanacion.com.py/deportes/2026/12/13/olimpia/</link></item>
<item><title>Suba del dolar</title><link>https://www.lanacion.com.py/negocios/2026/12/13/dolar/</link></item>
</channel></rss>"""


def test_link_contains_keeps_only_sports() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=RSS)))
    feeds = [{"name": "lanacion", "url": "https://x.test/rss", "link_contains": ["/deportes"]},
             {"name": "todo", "url": "https://y.test/rss"}]
    items, _ = RSSReader(feeds, {}, client).fetch_all({"lanacion": FeedState(), "todo": FeedState()},
                                                     datetime(2026, 12, 13, tzinfo=UTC))
    assert [i.title for i in items if i.feed == "lanacion"] == ["Olimpia campeon"]
    assert len([i for i in items if i.feed == "todo"]) == 2
