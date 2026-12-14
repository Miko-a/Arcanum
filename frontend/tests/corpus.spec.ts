import { expect, test } from '@playwright/test';

test('admin confirms a corpus rebuild and sees its status after reload', async ({ page }) => {
  const base = 'http://localhost:8100/admin';
  let job: 'queued' | 'succeeded' | null = null;
  let submissions = 0;
  let polls = 0;
  const headers = {
    'access-control-allow-origin': 'http://localhost:3100',
    'access-control-allow-credentials': 'true',
    'access-control-allow-headers': 'content-type, x-arcanum-request',
    'access-control-allow-methods': 'GET, POST',
  };
  const record = () => ({
    job_id: 1, status: job, embedding_model: 'qwen3-embedding:0.6b',
    chunks_total: 1, embeddings_total: 1, embeddings_done: job === 'succeeded' ? 1 : 0,
    finished_at: job === 'succeeded' ? '2026-12-13T07:00:00Z' : null, error: null,
  });
  await page.route(`${base}/dashboard`, route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    return route.fulfill({ headers, json: {
      characters: 1, guides: 1, chunks: 1, embedded_chunks: job === 'succeeded' ? 1 : 0,
      embedding_model: 'qwen3-embedding:0.6b', postgresql: true, pgvector: true,
      ollama: 'ready', groq_configured: false, latest_job: job ? record() : null,
    } });
  });
  await page.route(`${base}/corpus/rebuild`, route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    submissions += 1;
    job = 'queued';
    return route.fulfill({ status: 202, headers, json: record() });
  });
  await page.route(`${base}/corpus/rebuild/1`, route => {
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    polls += 1;
    return route.fulfill({ headers, json: record() });
  });

  await page.goto('/login');
  await page.getByLabel('Username').fill('admin');
  await page.getByLabel('Password').fill('e2e-only-password-123');
  await page.getByRole('button', { name: 'Masuk', exact: true }).click();
  const rebuild = page.getByRole('button', { name: 'Rebuild Corpus', exact: true });
  await rebuild.click();
  const confirm = page.getByRole('dialog', { name: 'Jalankan Rebuild Corpus?' });
  await confirm.getByRole('button', { name: 'Batal' }).click();
  expect(submissions).toBe(0);
  await rebuild.click();
  await confirm.getByRole('button', { name: 'Jalankan rebuild' }).click();
  await expect(page.getByRole('status')).toContainText('Menunggu');
  await expect(rebuild).toBeDisabled();

  await page.reload();
  await expect(page.getByRole('status')).toContainText('Menunggu');
  await expect(rebuild).toBeDisabled();
  job = 'succeeded';
  await expect(page.getByRole('status')).toContainText('Selesai');
  await expect(page.getByText('1 dari 1', { exact: true })).toBeVisible();
  await expect(rebuild).toBeEnabled();
  expect(submissions).toBe(1);
  expect(polls).toBeGreaterThan(0);
});
