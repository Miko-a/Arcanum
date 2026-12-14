import { test, expect, type Page } from '@playwright/test';

test.skip(!process.env.ARCANUM_E2E_CATALOG_SCHEMA, 'Catalog browser tests require an isolated PostgreSQL test schema.');

async function login(page: Page) {
  await page.goto('/login');
  await page.getByLabel('Username').fill('admin');
  await page.getByLabel('Password').fill('e2e-only-password-123');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  await expect(page).toHaveURL(/\/admin$/);
}

test('real API CRUD and search across the reference catalog', async ({ page }) => {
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
    if (title === 'Senjata') await dialog.getByLabel('Efek', { exact: true }).fill(
      'Increases Elemental Burst damage and improves energy regeneration for the active character after using a skill.',
    );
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
    if (title === 'Senjata') {
      const region = main.getByRole('region', { name: 'Tabel Senjata' });
      for (const width of [900, 375]) {
        await page.setViewportSize({ width, height: 900 });
        await expect(main.getByRole('slider')).toHaveCount(0);
        expect(await region.evaluate(element => element.scrollWidth > element.clientWidth)).toBe(true);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
        await region.press('ArrowRight');
        await expect.poll(() => region.evaluate(element => element.scrollLeft)).toBeGreaterThan(0);
        await region.evaluate(element => { element.scrollLeft = element.scrollWidth; });
        const editButton = region.getByRole('button', { name: `Edit ${name} Updated` });
        await expect(editButton).toBeInViewport();
        expect(await editButton.evaluate(element => element.getBoundingClientRect().height)).toBeLessThan(50);
        await expect(region.locator('td[data-column="effect"]')).toHaveCSS('text-align', 'justify');
        await region.evaluate(element => { element.scrollLeft = 0; });
      }
      await page.setViewportSize({ width: 1600, height: 900 });
      await expect.poll(() => region.evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0);
    }
    await nav.getByRole('link', { name: 'Ringkasan' }).click();
  }

  await page.screenshot({ path: 'test-results/admin-desktop.png', fullPage: true, caret: 'initial' });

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
