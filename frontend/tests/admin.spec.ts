import { test, expect, type Page } from '@playwright/test';

async function login(page: Page) {
  await page.goto('/login');
  await page.getByLabel('Username').fill('admin');
  await page.getByLabel('Password').fill('e2e-only-password-123');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await expect(page).toHaveURL(/\/admin$/);
}

test('real API CRUD, search, validation and restricted deletion across the catalog', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await login(page);
  const nav = page.getByRole('navigation', { name: 'Navigasi admin' });
  const dialog = page.getByRole('dialog');
  const main = page.getByRole('main');
  await expect(main.getByRole('heading', { name: 'Pengelolaan data' })).toBeVisible();

  for (const [title, singular, name] of [
    ['Karakter', 'karakter', 'Fixture Character'],
    ['Senjata', 'senjata', 'Fixture Sword'],
    ['Artefak', 'set artefak', 'Fixture Artifact'],
  ]) {
    await main.getByRole('link', { name: title, exact: true }).click();
    await expect(nav.getByRole('link', { name: title, exact: true })).toHaveAttribute('aria-current', 'page');
    await expect(main.getByText(`Belum ada ${singular}`, { exact: true })).toBeVisible();
    await page.getByRole('button', { name: `Tambah ${singular}`, exact: true }).click();
    await dialog.getByLabel('Nama', { exact: true }).fill(name);
    if (title === 'Karakter') await dialog.getByLabel('Elemen').selectOption('Hydro');
    if (title !== 'Artefak') {
      await dialog.getByLabel('Jenis senjata').selectOption('Sword');
      await dialog.getByLabel('Rarity').fill('4');
    }
    await dialog.getByRole('button', { name: 'Simpan' }).click();
    await expect(main.getByRole('status')).toContainText('ditambahkan');
    await page.getByRole('button', { name: `Edit ${name}`, exact: true }).click();
    await dialog.getByLabel('Nama', { exact: true }).fill(`${name} Updated`);
    await dialog.getByRole('button', { name: 'Simpan' }).click();
    await expect(main.getByRole('status')).toContainText('disimpan');
    const search = main.getByRole('searchbox');
    await search.fill('no match');
    await expect(main.getByText('Tidak ada hasil pencarian')).toBeVisible();
    await search.fill('updated');
    await expect(main.getByRole('rowheader', { name: `${name} Updated` })).toBeVisible();
    await nav.getByRole('link', { name: 'Ringkasan' }).click();
  }

  await nav.getByRole('link', { name: 'Rekomendasi build' }).click();
  await main.getByRole('button', { name: 'Tambah rekomendasi' }).click();
  await dialog.getByLabel('Karakter', { exact: true }).selectOption({ label: 'Fixture Character Updated' });
  await dialog.getByLabel('Item rekomendasi').selectOption({ label: 'Fixture Sword Updated' });
  await dialog.getByLabel('Role build').fill('Support');
  await dialog.getByLabel('Peringkat').fill('1');
  await dialog.getByLabel('Alasan').fill('  ');
  await dialog.getByLabel('Sumber').fill('Fixture guide');
  await dialog.getByRole('button', { name: 'Simpan' }).click();
  await expect(dialog.getByRole('alert')).toContainText('Isi alasan');
  await dialog.getByLabel('Alasan').fill('Fixture reason');
  await dialog.getByRole('button', { name: 'Simpan' }).click();
  await expect(main.getByRole('status')).toContainText('ditambahkan');

  await nav.getByRole('link', { name: 'Senjata', exact: true }).click();
  await main.getByRole('button', { name: 'Hapus Fixture Sword Updated' }).click();
  await dialog.getByRole('button', { name: 'Hapus data' }).click();
  await expect(dialog.getByRole('alert')).toContainText('masih dipakai');
  await dialog.getByRole('button', { name: 'Batal' }).click();
  await expect(dialog).not.toBeVisible();

  await nav.getByRole('link', { name: 'Rekomendasi build' }).click();
  await main.getByRole('button', { name: 'Edit Fixture Character Updated' }).click();
  await dialog.getByLabel('Item rekomendasi').selectOption({ label: 'Fixture Artifact Updated' });
  await dialog.getByRole('button', { name: 'Simpan' }).click();
  await expect(main.getByRole('cell', { name: 'Fixture Artifact Updated' })).toBeVisible();
  await page.screenshot({ path: 'test-results/admin-desktop.png', fullPage: true, caret: 'initial' });
  await main.getByRole('button', { name: 'Hapus Fixture Character Updated' }).click();
  await dialog.getByRole('button', { name: 'Hapus data' }).click();
  await expect(main.getByRole('status')).toContainText('dihapus');

  for (const [title, name] of [['Karakter', 'Character'], ['Senjata', 'Sword'], ['Artefak', 'Artifact']]) {
    await nav.getByRole('link', { name: title, exact: true }).click();
    await main.getByRole('button', { name: `Hapus Fixture ${name} Updated` }).click();
    await dialog.getByRole('button', { name: 'Hapus data' }).click();
    await expect(main.getByRole('status')).toContainText('dihapus');
  }
  expect(errors).toEqual([]);
});

test('mobile drawer, load failure, retry and dialog keyboard behavior', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await login(page);
  const trigger = page.getByRole('button', { name: 'Buka menu admin' });
  await trigger.click();
  const menu = page.getByRole('dialog', { name: 'Menu admin' });
  await expect(menu).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(trigger).toBeFocused();
  await trigger.click();
  await menu.getByRole('button', { name: 'Tutup menu admin' }).click();
  await expect(menu).not.toBeVisible();
  const target = 'http://localhost:8100/admin/characters';
  await page.route(target, route => route.abort());
  await trigger.click();
  await menu.getByRole('link', { name: 'Karakter' }).click();
  await expect(page).toHaveURL(/\/admin\/characters$/);
  await expect(menu).not.toBeVisible();
  await expect(page.getByRole('main').getByRole('alert')).toContainText('Server tidak dapat dihubungi');
  await page.unroute(target);
  await page.getByRole('button', { name: 'Muat ulang' }).click();
  const add = page.getByRole('button', { name: 'Tambah karakter' });
  await expect(add).toBeEnabled();
  await add.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog', { name: 'Tambah karakter' })).toBeVisible();
  await page.screenshot({ path: 'test-results/admin-mobile.png', fullPage: true, caret: 'initial' });
  await page.keyboard.press('Escape');
  await expect(add).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});
