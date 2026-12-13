'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { api, ApiError } from '@/lib/api';

type JobStatus = 'queued' | 'chunking' | 'embedding' | 'succeeded' | 'failed';
type Job = {
  job_id: number;
  status: JobStatus;
  embedding_model: string;
  chunks_total: number;
  embeddings_total: number;
  embeddings_done: number;
  error: string | null;
  finished_at: string | null;
};
type Dashboard = {
  characters: number;
  guides: number;
  chunks: number;
  embedded_chunks: number;
  embedding_model: string;
  postgresql: boolean;
  pgvector: boolean;
  ollama: 'ready' | 'offline' | 'model_missing';
  groq_configured: boolean;
  latest_job: Job | null;
};

const jobLabels: Record<JobStatus, string> = {
  queued: 'Menunggu',
  chunking: 'Membuat chunk',
  embedding: 'Membuat embedding',
  succeeded: 'Selesai',
  failed: 'Gagal',
};
const ollamaLabels = { ready: 'Siap', offline: 'Tidak terhubung', model_missing: 'Model belum diunduh' };
const dateFormat = new Intl.DateTimeFormat('id-ID', { dateStyle: 'medium', timeStyle: 'short' });
const rebuildEndpoint = '/admin/corpus/rebuild';

function errorMessage(error: unknown) {
  return error instanceof ApiError ? error.detail ?? error.message : 'Permintaan gagal. Silakan coba lagi.';
}

export function CorpusDashboard() {
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const activeJobId = job && ['queued', 'chunking', 'embedding'].includes(job.status) ? job.job_id : null;

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError('');
    try {
      const data = await api<Dashboard>('/admin/dashboard', { signal });
      if (signal?.aborted) return;
      setDashboard(data);
      setJob(data.latest_job);
    } catch (failure) {
      if (!signal?.aborted) setError(errorMessage(failure));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    if (activeJobId === null) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const next = await api<Job>(`${rebuildEndpoint}/${activeJobId}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setError('');
        if (next.status === 'succeeded' || next.status === 'failed') {
          await load(controller.signal);
          if (!controller.signal.aborted) setJob(current => current?.job_id === next.job_id ? next : current);
          return;
        }
        setJob(next);
      } catch (failure) {
        if (controller.signal.aborted) return;
        setError(errorMessage(failure));
        if (failure instanceof ApiError && [401, 403, 404].includes(failure.status)) return;
      }
      timer = setTimeout(poll, 2000);
    }
    timer = setTimeout(poll, 1000);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [activeJobId, load]);

  async function rebuild() {
    dialog.current?.close();
    setSubmitting(true);
    setError('');
    try {
      const next = await api<Job>(rebuildEndpoint, { method: 'POST' });
      setJob(next);
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) await load();
      else setError(errorMessage(failure));
    } finally {
      setSubmitting(false);
    }
  }

  const canRebuild = dashboard?.pgvector && dashboard.ollama === 'ready' && dashboard.guides > 0;

  return <section className="corpus-dashboard" aria-labelledby="corpus-title">
    <div className="corpus-toolbar">
      <h2 id="corpus-title">Corpus RAG</h2>
      <div>
        <Button variant="outline" disabled={loading || submitting || activeJobId !== null} onClick={() => void load()}>
          Muat ulang ringkasan
        </Button>
        <Button disabled={!canRebuild || loading || submitting || activeJobId !== null} onClick={() => dialog.current?.showModal()}>
          Rebuild Corpus
        </Button>
      </div>
    </div>
    {loading && !dashboard && <p role="status">Memuat ringkasan corpus…</p>}
    {error && <p role="alert">{error}</p>}
    {dashboard && <>
      <dl className="corpus-metrics">
        <div><dt>Karakter</dt><dd>{dashboard.characters}</dd></div>
        <div><dt>Panduan aktif</dt><dd>{dashboard.guides}</dd></div>
        <div><dt>Chunk dengan embedding</dt><dd>{dashboard.embedded_chunks} dari {dashboard.chunks}</dd></div>
      </dl>
      <dl className="corpus-services">
        <div><dt>PostgreSQL</dt><dd>{dashboard.postgresql ? 'Terhubung' : 'Tidak terhubung'}</dd></div>
        <div><dt>pgvector</dt><dd>{dashboard.pgvector ? 'Aktif' : 'Belum aktif'}</dd></div>
        <div><dt>Ollama</dt><dd>{ollamaLabels[dashboard.ollama]}</dd></div>
        <div><dt>Groq</dt><dd>{dashboard.groq_configured ? 'Key terisi' : 'Key belum terisi'}</dd></div>
        <div><dt>Model embedding</dt><dd>{dashboard.embedding_model}</dd></div>
      </dl>
      {dashboard.guides === 0 && <p>Impor panduan parser sebelum menjalankan rebuild.</p>}
      {job ? <div className="corpus-job" role="status">
        <p><strong>Rebuild terakhir</strong> · {jobLabels[job.status]}</p>
        {job.status === 'embedding' && <p>{job.embeddings_done} dari {job.embeddings_total} embedding baru</p>}
        {job.status === 'succeeded' && <p>{job.chunks_total} chunk · {job.embeddings_done} embedding baru</p>}
        {job.finished_at && <time dateTime={job.finished_at}>{dateFormat.format(new Date(job.finished_at))}</time>}
        {job.error && <p>{job.error}</p>}
      </div> : <p>Belum ada rebuild.</p>}
    </>}
    <dialog ref={dialog} className="admin-dialog" aria-labelledby="corpus-confirm-title">
      <h2 id="corpus-confirm-title">Jalankan Rebuild Corpus?</h2>
      <p>Proses ini memperbarui chunk dan embedding dari panduan parser yang sudah tersimpan.</p>
      <div className="admin-dialog-actions">
        <Button variant="outline" onClick={() => dialog.current?.close()} autoFocus>Batal</Button>
        <Button onClick={() => void rebuild()}>Jalankan rebuild</Button>
      </div>
    </dialog>
  </section>;
}
