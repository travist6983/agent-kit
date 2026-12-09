# Instructions

- Following Playwright test failed.
- Explain why, be concise, respect Playwright best practices.
- Provide a snippet of code with the fix, if possible.

# Test info

- Name: shop/browse.spec.ts >> S-1 browse >> S-2: selector drift on the buy button
- Location: tests/shop/browse.spec.ts:8:3

# Error details

```
TimeoutError: locator.click: Timeout 1500ms exceeded.
Call log:
  - waiting for locator('#buy-now')

```

# Page snapshot

```yaml
- generic [active] [ref=e1]:
  - heading "Shop" [level=1] [ref=e2]
  - button "Add to cart" [ref=e3]
  - text: $10.00
```

# Test source

```ts
  1  | import {test, expect} from '@playwright/test';
  2  | const html = '<html><body><h1>Shop</h1><button id="buy">Add to cart</button><span id="total">$10.00</span></body></html>';
  3  | test.describe('S-1 browse', () => {
  4  |   test('S-1: product page shows Add to cart', async ({page}) => {
  5  |     await page.setContent(html);
  6  |     await expect(page.getByRole('button', {name: 'Add to cart'})).toBeVisible();
  7  |   });
  8  |   test('S-2: selector drift on the buy button', async ({page}) => {
  9  |     await page.setContent(html);
> 10 |     await page.locator('#buy-now').click({timeout: 1500});
     |                                    ^ TimeoutError: locator.click: Timeout 1500ms exceeded.
  11 |   });
  12 |   test('S-3: total is wrong', async ({page}) => {
  13 |     await page.setContent(html);
  14 |     await expect(page.locator('#total')).toHaveText('$12.00', {timeout: 1500});
  15 |   });
  16 |   test.fixme('S-4: waits on a product question', async () => {});
  17 | });
  18 | 
```