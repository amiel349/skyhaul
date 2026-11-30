"""The browser layer: pages (routes), panels (regions of a page) and widgets (reusable
controls), each built around an injected root, and the browser sessions behind them.

Page objects expose actions and locators and never assert: tests assert with Playwright's
``expect``, which waits."""
