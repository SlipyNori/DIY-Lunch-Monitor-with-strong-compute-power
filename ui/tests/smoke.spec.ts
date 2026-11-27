import { expect, test } from '@playwright/test';

test('mock simulate shot shows a plausible ball speed in the Live panel', async ({ page }) => {
  await page.goto('/');

  // The club picker opens on every load; dismiss it, keeping the default club.
  await page.getByRole('button', { name: 'Close Select club' }).click();

  await page.getByRole('button', { name: /simulate/i }).click();

  const ballSpeed = page
    .locator('.live-panel__grid .metric-card')
    .filter({ hasText: /ball speed/i })
    .locator('.metric-card__value');
  await expect(ballSpeed).toHaveText(/^\d+(\.\d+)?$/, { timeout: 5000 });
  const value = Number((await ballSpeed.textContent())!.trim());
  expect(value).toBeGreaterThanOrEqual(120);
  expect(value).toBeLessThanOrEqual(175);
});
