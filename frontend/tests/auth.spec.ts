import { test, expect } from '@playwright/test';

test('guest routes, invalid login, user login, admin denial, refresh and logout', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  for (const path of ['/chat', '/admin']) {
    await page.goto(path);
    await expect(page).toHaveURL(/\/login$/);
  }
  await page.getByLabel('Username').fill('user');
  await page.getByLabel('Password').fill('wrong');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await expect(page.locator('form').getByRole('alert')).toContainText('Username atau password salah');
  await page.getByLabel('Password').fill('e2e-only-password-123');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Genshin Build Advisor', exact: true })).toBeVisible();
  await page.goto('/admin');
  await expect(page).toHaveURL(/\/chat$/);
  await page.getByRole('button', { name: 'Keluar' }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.goto('/chat');
  await expect(page).toHaveURL(/\/login$/);
  expect(errors).toEqual([]);
});

test('admin login and logout on mobile, keyboard focus and no overflow', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto('/login');
  await page.keyboard.press('Tab');
  await expect(page.getByLabel('Username')).toBeFocused();
  await page.keyboard.type('admin');
  await page.keyboard.press('Tab');
  await page.keyboard.type('e2e-only-password-123');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/admin$/);
  await expect(page.getByRole('heading', { name: 'Pengelolaan data' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole('button', { name: 'Buka menu admin' }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Keluar' }).click();
  await expect(page).toHaveURL(/\/login$/);
  await page.screenshot({ path: 'test-results/login-mobile.png', fullPage: true, caret: 'initial' });
});

test('loading, network failure and retry', async ({ page }) => {
  await page.goto('/login');
  await page.getByLabel('Username').fill('user');
  await page.getByLabel('Password').fill('e2e-only-password-123');
  await page.route('**/auth/login', async route => {
    await new Promise(resolve => setTimeout(resolve, 500));
    await route.abort();
  });
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Memeriksa akun...' })).toBeDisabled();
  await expect(page.locator('form').getByRole('alert')).toContainText('Server tidak dapat dihubungi');
  await expect(page.getByRole('button', { name: 'Masuk', exact: true })).toBeEnabled();
  await page.screenshot({ path: 'test-results/login-error.png', fullPage: true, caret: 'initial' });
  await page.unroute('**/auth/login');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await page.route('**/auth/logout', route => route.abort());
  await page.getByRole('button', { name: 'Keluar' }).click();
  await expect(page.locator('aside').getByRole('alert')).toContainText('Gagal keluar');
  await page.unroute('**/auth/logout');
  await page.getByRole('button', { name: 'Keluar' }).click();
  await expect(page).toHaveURL(/\/login$/);
});
