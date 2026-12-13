import { expect, test } from '@playwright/test';

test('admin imports, refreshes, excludes, and reactivates a Prydwen guide', async ({ page }) => {
  let guide = {
    document_id: 1, character: 'Raiden Shogun', include_in_corpus: true,
    source_url: 'https://www.prydwen.gg/genshin-impact/characters/raiden-shogun/',
    source_last_updated: 'Revision 1', parsing_status: 'parsed', chunk_count: 1,
  };
  let imported = false;
  await page.route(/^http:\/\/localhost:8100\/admin\/knowledge(?:\/.*)?$/, async route => {
    const headers = {
      'access-control-allow-origin': 'http://localhost:3100',
      'access-control-allow-credentials': 'true',
      'access-control-allow-headers': 'content-type, x-arcanum-request',
      'access-control-allow-methods': 'GET, POST, PUT, DELETE',
    };
    const method = route.request().method();
    if (method === 'OPTIONS') return route.fulfill({ headers, status: 204 });
    if (method === 'GET') return route.fulfill({
      headers,
      json: route.request().url().endsWith('/1')
        ? { ...guide, sections: [{ title: 'Weapon overview', content: 'Parsed recommendation text' }] }
        : imported ? [guide] : [],
    });
    if (method === 'POST') {
      expect(route.request().postDataJSON()).toEqual({ character: 'Raiden Shogun' });
      imported = true;
    }
    if (method === 'DELETE') {
      guide = { ...guide, include_in_corpus: false };
      return route.fulfill({ headers, status: 204 });
    }
    if (method === 'PUT') {
      guide = route.request().url().endsWith('/activate')
        ? { ...guide, include_in_corpus: true } : { ...guide, source_last_updated: 'Revision 2' };
    }
    return route.fulfill({ headers, json: guide });
  });

  await page.goto('/login');
  await page.getByLabel('Username').fill('admin');
  await page.getByLabel('Password').fill('e2e-only-password-123');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await page.getByRole('navigation', { name: 'Navigasi admin' }).getByRole('link', { name: 'Rekomendasi build' }).click();
  const dialog = page.getByRole('dialog');
  await page.getByRole('button', { name: 'Tambah panduan', exact: true }).click();
  await dialog.getByLabel('Nama karakter').fill('Raiden Shogun');
  await dialog.getByRole('button', { name: 'Tambah panduan', exact: true }).click();
  const row = page.getByRole('row').filter({ hasText: 'Raiden Shogun' });
  await expect(row.getByRole('link', { name: 'Prydwen' })).toBeVisible();
  await row.getByRole('button', { name: 'Lihat hasil parser' }).click();
  await dialog.getByText('Weapon overview').click();
  await expect(dialog.getByText('Parsed recommendation text')).toBeVisible();
  await dialog.getByRole('button', { name: 'Tutup' }).click();
  await row.getByRole('button', { name: 'Perbarui dari Prydwen' }).click();
  await dialog.getByRole('button', { name: 'Perbarui dari Prydwen' }).click();
  await expect(row).toContainText('Revision 2');
  await row.getByRole('button', { name: 'Keluarkan dari corpus' }).click();
  await dialog.getByRole('button', { name: 'Keluarkan dari corpus' }).click();
  await expect(row).toContainText('Dikeluarkan');
  await row.getByRole('button', { name: 'Aktifkan kembali' }).click();
  await dialog.getByRole('button', { name: 'Aktifkan kembali' }).click();
  await expect(row.getByRole('cell', { name: 'Aktif', exact: true })).toBeVisible();
  await page.setViewportSize({ width: 375, height: 820 });
  const region = page.getByRole('region', { name: 'Panduan Prydwen' });
  await expect(region.getByRole('columnheader', { name: 'Corpus' })).toHaveCSS('white-space', 'nowrap');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(await region.evaluate(element => element.scrollWidth > element.clientWidth)).toBe(true);
  await region.evaluate(element => { element.scrollLeft = element.scrollWidth; });
  await expect(row.getByRole('button', { name: 'Keluarkan dari corpus' })).toBeInViewport();
});
