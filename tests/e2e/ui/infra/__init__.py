"""The browser layer: pages (routes), panels (regions of a page) and widgets (reusable
controls), and the browser sessions behind them.

Each page, panel, widget and row has a ``...Locators`` class above it in the same file and
holds one as ``self.locators``. Only that class builds locators; the object holds the
actions. Nothing here asserts: tests assert on ``x.locators.y`` with Playwright's
``expect``, which waits (the ``e2e-tests`` skill)."""
