import sys
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(scope="module")
def browser():
    # 동기 Playwright의 이벤트 루프가 다른 모듈의 asyncio.run에 영향을 주지 않게 한다.
    # browser.new_page()는 호출할 때마다 독립된 컨텍스트를 만들고 페이지와 함께 닫는다.
    with sync_playwright() as runtime, runtime.chromium.launch() as instance:
        yield instance
