import { test, expect } from '@playwright/test';

test.beforeEach(async ({ page }) => {
  await page.goto('/login');
  await page.getByLabel('Username').fill('user');
  await page.getByLabel('Password').fill('e2e-only-password-123');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await expect(page).toHaveURL(/\/chat$/);
});

test('empty state, multiline, answer, sources and new chat through FastAPI', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await expect(page.getByRole('heading', { name: 'Build apa yang ingin kamu bahas?' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Kirim pertanyaan' })).toBeDisabled();
  const input = page.getByLabel('Pertanyaan Anda');
  await input.fill('Furina');
  await input.press('Shift+Enter');
  await input.pressSequentially('support?');
  await expect(input).toHaveValue('Furina\nsupport?');
  await input.press('Enter');
  await expect(page.getByRole('status')).toContainText('Mencari referensi');
  await expect(input).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Chat baru' })).toBeDisabled();
  await expect(page.getByRole('article', { name: 'Jawaban Arcanum' })).toContainText('[Fixture test]');
  await expect(page.getByRole('article', { name: 'Jawaban Arcanum' })).toContainText('<script>alert(1)</script>');
  await expect(input).toBeFocused();
  const source = page.getByRole('link', { name: /Test fixture · Guide fixture/ });
  await expect(source).toHaveAttribute('href', 'https://example.com/guide');
  await page.context().route('https://example.com/guide', route => route.fulfill({ body: 'Source fixture' }));
  const popupPromise = page.waitForEvent('popup');
  await source.click();
  const popup = await popupPromise;
  await popup.waitForLoadState();
  await expect(popup).toHaveURL('https://example.com/guide');
  await popup.close();
  await page.screenshot({ path: 'test-results/chat-desktop.png', fullPage: true, caret: 'initial' });
  await page.getByRole('button', { name: 'Chat baru' }).click();
  await expect(page.getByRole('article')).toHaveCount(0);
  await expect(input).toHaveValue('');
  expect(errors).toEqual([]);
});

test('backend failure, retry, no sources, timeout and session expiration', async ({ page }) => {
  const input = page.getByLabel('Pertanyaan Anda');
  await input.fill('fixture error');
  await page.getByRole('button', { name: 'Kirim pertanyaan' }).click();
  await expect(page.locator('main').getByRole('alert')).toContainText('Jawaban belum dapat dimuat');
  await expect(input).toHaveValue('fixture error');
  await input.fill('fixture no sources');
  await input.press('Enter');
  await expect(page.getByRole('article', { name: 'Jawaban Arcanum' })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Sumber jawaban' })).toHaveCount(0);
  await input.fill('fixture timeout');
  await input.press('Enter');
  await expect(page.locator('main').getByRole('alert')).toContainText('terlalu lama');
  await page.context().clearCookies();
  await input.fill('Furina?');
  await input.press('Enter');
  await expect(page).toHaveURL(/\/login$/);
});

test('mobile drawer, Escape, keyboard focus, no overflow and logout', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const menu = page.getByRole('button', { name: 'Buka menu' });
  await menu.click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).not.toBeVisible();
  await expect(menu).toBeFocused();
  await menu.click();
  await page.getByRole('button', { name: 'Tutup menu' }).click();
  await page.getByLabel('Pertanyaan Anda').fill('Furina support?');
  await page.getByRole('button', { name: 'Kirim pertanyaan' }).click();
  await expect(page.getByRole('article', { name: 'Jawaban Arcanum' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: 'test-results/chat-mobile.png', fullPage: true, caret: 'initial' });
  await menu.click();
  await page.getByRole('button', { name: 'Chat baru' }).click();
  await expect(page.getByRole('dialog')).not.toBeVisible();
  await expect(page.getByRole('article')).toHaveCount(0);
  await menu.click();
  await page.getByRole('button', { name: 'Keluar' }).click();
  await expect(page).toHaveURL(/\/login$/);
});

test('unconfigured service and browser network error keep draft', async ({ page }) => {
  const input = page.getByLabel('Pertanyaan Anda');
  await page.route('**/chat', async route => {
    if (route.request().method() === 'POST') await route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"RAG service is not configured"}' });
    else await route.continue();
  });
  await input.fill('Furina?');
  await input.press('Enter');
  await expect(page.locator('main').getByRole('alert')).toContainText('belum dikonfigurasi');
  await expect(input).toHaveValue('Furina?');
  await page.unroute('**/chat');
  await page.route('**/chat', route => route.request().method() === 'POST' ? route.abort() : route.continue());
  await input.press('Enter');
  await expect(page.locator('main').getByRole('alert')).toContainText('Periksa koneksi');
  await expect(input).toHaveValue('Furina?');
});
