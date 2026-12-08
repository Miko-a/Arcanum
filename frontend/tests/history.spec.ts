import { test, expect, type Page } from '@playwright/test';

async function login(page: Page, username: string) {
  await page.goto('/login');
  await page.getByLabel('Username').fill(username);
  await page.getByLabel('Password').fill('e2e-only-password-123');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await expect(page).toHaveURL(/\/chat$/);
}

test('create, reopen, continue and delete a saved conversation', async ({ page }) => {
  await login(page, 'reader');
  await expect(page.getByRole('navigation', { name: 'Riwayat percakapan' }).getByText('Belum ada percakapan.')).toBeVisible();
  await page.getByRole('button', { name: 'Chat baru' }).click();
  await expect(page).toHaveURL(/\/chat\/\d+$/);
  const savedUrl = page.url();
  await page.getByLabel('Pertanyaan Anda').fill('Panduan build Mualani?');
  await page.getByRole('button', { name: 'Kirim pertanyaan' }).click();
  const historyLink = page.getByRole('link', { name: 'Panduan build Mualani?' });
  await expect(historyLink).toHaveAttribute('aria-current', 'page');
  await page.reload();
  await expect(page.getByRole('article', { name: 'Pesan Anda' })).toContainText('Panduan build Mualani?');
  await expect(page.getByRole('link', { name: /Guide fixture/ })).toBeVisible();
  await page.getByRole('button', { name: 'Chat baru' }).click();
  await expect(page.getByRole('heading', { name: 'Build apa yang ingin kamu bahas?' })).toBeVisible();
  await historyLink.click();
  await expect(page).toHaveURL(savedUrl);
  await page.getByLabel('Pertanyaan Anda').fill('Senjata alternatif?');
  await page.getByLabel('Pertanyaan Anda').press('Enter');
  await expect(page.getByRole('article', { name: 'Jawaban Arcanum' })).toHaveCount(2);
  await page.screenshot({ path: 'test-results/history-desktop.png', fullPage: true, caret: 'initial' });

  const remove = page.getByRole('button', { name: 'Hapus chat' });
  await remove.click();
  await page.getByRole('button', { name: 'Batal' }).click();
  await expect(remove).toBeFocused();
  await remove.click();
  await page.keyboard.press('Escape');
  await expect(remove).toBeFocused();
  await remove.click();
  await page.getByRole('button', { name: 'Hapus percakapan' }).click();
  await expect(page).toHaveURL(/\/chat$/);
  await expect(historyLink).toHaveCount(0);
  await page.goto(savedUrl);
  await expect(page.getByRole('heading', { name: 'Percakapan tidak ditemukan' })).toBeVisible();
  await expect(page.getByLabel('Pertanyaan Anda')).toHaveCount(0);
});

test('mobile history, account isolation and retry after a load failure', async ({ browser, page }) => {
  await login(page, 'user');
  await page.getByLabel('Pertanyaan Anda').fill('Percakapan pribadi user');
  await page.getByLabel('Pertanyaan Anda').press('Enter');
  await expect(page).toHaveURL(/\/chat\/\d+$/);
  await expect(page.getByRole('article', { name: 'Jawaban Arcanum' })).toBeVisible();
  const privateUrl = page.url();

  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole('button', { name: 'Buka menu' }).click();
  const drawer = page.getByRole('dialog', { name: 'Menu akun dan percakapan' });
  await expect(drawer.getByRole('link', { name: 'Percakapan pribadi user' })).toHaveAttribute('aria-current', 'page');
  await page.screenshot({ path: 'test-results/history-mobile.png', fullPage: true, caret: 'initial' });
  await drawer.getByRole('link', { name: 'Percakapan pribadi user' }).click();
  await expect(drawer).not.toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);

  const other = await browser.newContext();
  try {
    const reader = await other.newPage();
    await login(reader, 'reader');
    await reader.goto(privateUrl);
    await expect(reader.getByRole('heading', { name: 'Percakapan tidak ditemukan' })).toBeVisible();
    await expect(reader.getByText('Percakapan pribadi user')).toHaveCount(0);
  } finally {
    await other.close();
  }

  const listUrl = 'http://localhost:8100/conversations';
  const detailUrl = `http://localhost:8100/conversations/${privateUrl.split('/').at(-1)}`;
  await page.setViewportSize({ width: 1280, height: 720 });
  await page.route(listUrl, route => route.abort());
  await page.route(detailUrl, route => route.abort());
  await page.reload();
  await expect(page.getByRole('navigation', { name: 'Riwayat percakapan' }).getByRole('alert')).toHaveText('Riwayat gagal dimuat.');
  await expect(page.getByRole('heading', { name: 'Percakapan gagal dimuat' })).toBeVisible();
  await page.unroute(listUrl);
  await page.unroute(detailUrl);
  await page.getByRole('button', { name: 'Muat ulang riwayat' }).click();
  await page.getByRole('button', { name: 'Muat ulang percakapan' }).click();
  await expect(page.getByRole('link', { name: 'Percakapan pribadi user' })).toBeVisible();
  await expect(page.getByRole('article', { name: 'Pesan Anda' })).toContainText('Percakapan pribadi user');
});
