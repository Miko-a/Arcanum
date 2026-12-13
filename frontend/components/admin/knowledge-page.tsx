'use client';

import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { api, ApiError } from '@/lib/api';
import { catalogInfo } from './resources';

type Guide = {
  document_id: number;
  character: string;
  source_url: string;
  source_last_updated: string | null;
  include_in_corpus: boolean;
  parsing_status: 'parsed' | 'parsed_with_warnings' | 'failed' | null;
  chunk_count: number;
};
type Action = { kind: 'import' } | { kind: 'view' | 'refresh' | 'remove' | 'activate'; guide: Guide };
type Section = { title: string; content: string };

const endpoint = '/admin/knowledge';
const parsing = { parsed: 'Selesai', parsed_with_warnings: 'Ada catatan', failed: 'Gagal' };
const labels = {
  import: 'Tambah panduan', view: 'Lihat hasil parser', refresh: 'Perbarui dari Prydwen',
  remove: 'Keluarkan dari corpus', activate: 'Aktifkan kembali',
};

function errorMessage(failure: unknown) {
  return failure instanceof ApiError ? failure.detail ?? failure.message : 'Permintaan gagal. Silakan coba lagi.';
}

export function KnowledgePage() {
  const [guides, setGuides] = useState<Guide[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [submitError, setSubmitError] = useState('');
  const [feedback, setFeedback] = useState('');
  const [query, setQuery] = useState('');
  const [action, setAction] = useState<Action | null>(null);
  const [sections, setSections] = useState<Section[] | null>(null);
  const [saving, setSaving] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError('');
    try {
      const rows = await api<Guide[]>(endpoint, { signal });
      if (!signal?.aborted) setGuides(rows);
    } catch (failure) {
      if (!signal?.aborted) setLoadError(errorMessage(failure));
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
    if (action && !dialog.current?.open) dialog.current?.showModal();
  }, [action]);

  useEffect(() => {
    if (action?.kind !== 'view') return;
    const controller = new AbortController();
    api<{ sections: Section[] }>(`${endpoint}/${action.guide.document_id}`, { signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setSections(result.sections); })
      .catch(failure => { if (!controller.signal.aborted) setSubmitError(errorMessage(failure)); });
    return () => controller.abort();
  }, [action]);

  function open(next: Action) {
    setSubmitError('');
    setFeedback('');
    setSections(null);
    setAction(next);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || action.kind === 'view' || saving) return;
    setSaving(true);
    setSubmitError('');
    try {
      if (action.kind === 'import') {
        const character = String(new FormData(event.currentTarget).get('character')).trim();
        await api(endpoint, { method: 'POST', body: JSON.stringify({ character }) });
      } else {
        const target = `${endpoint}/${action.guide.document_id}`;
        if (action.kind === 'remove') await api(target, { method: 'DELETE' });
        else await api(action.kind === 'activate' ? `${target}/activate` : target, { method: 'PUT' });
      }
      dialog.current?.close();
      setFeedback(action.kind === 'remove' ? 'Panduan dikeluarkan dari corpus.' : 'Panduan berhasil disimpan.');
      await load();
      addButton.current?.focus();
    } catch (failure) {
      setSubmitError(errorMessage(failure));
    } finally {
      setSaving(false);
    }
  }

  const shown = guides.filter(guide => guide.character.toLowerCase().includes(query.trim().toLowerCase()));
  const info = catalogInfo.knowledge;

  return <>
    <header><h1>{info.title}</h1><p>{info.description}</p></header>
    <p>Jalankan <Link href="/admin">Rebuild Corpus</Link> setelah mengimpor atau memperbarui panduan agar chat memakai versi tersebut.</p>
    <div className="admin-toolbar">
      <div><label htmlFor="guide-search">Cari karakter</label><input id="guide-search" type="search" value={query} onChange={event => setQuery(event.target.value)} /></div>
      <Button ref={addButton} disabled={loading || !!loadError} onClick={() => open({ kind: 'import' })}>{labels.import}</Button>
    </div>
    <p role="status" className="admin-feedback">{loading ? 'Memuat panduan…' : feedback}</p>
    {loadError && <div><p role="alert" className="error">{loadError}</p><Button variant="outline" onClick={() => void load()}>Muat ulang</Button></div>}
    {!loading && !loadError && (shown.length ? <div className="admin-table-wrap" role="region" aria-label="Panduan Prydwen" tabIndex={0}>
      <table className="admin-catalog-table" data-resource="knowledge">
        <colgroup>
          <col data-column="name" />
          <col />
          <col data-column="parser" />
          <col data-column="corpus" />
          <col data-column="actions" />
        </colgroup>
        <thead><tr><th scope="col">Karakter</th><th scope="col">Sumber</th><th scope="col">Parser</th><th scope="col">Corpus</th><th scope="col">Tindakan</th></tr></thead>
        <tbody>{shown.map(guide => <tr key={guide.document_id}>
          <th scope="row">{guide.character}</th>
          <td>{guide.source_url.startsWith('https://www.prydwen.gg/') || guide.source_url.startsWith('https://prydwen.gg/')
            ? <a href={guide.source_url} target="_blank" rel="noreferrer">Prydwen</a> : 'Prydwen'}
          {guide.source_last_updated && <div>{guide.source_last_updated}</div>}</td>
          <td>{guide.parsing_status ? parsing[guide.parsing_status] : 'Belum diparse'}<div>{guide.chunk_count} chunk</div></td>
          <td>{guide.include_in_corpus ? 'Aktif' : 'Dikeluarkan'}</td>
          <td><div className="admin-row-actions">
            <Button variant="outline" onClick={() => open({ kind: 'view', guide })}>{labels.view}</Button>
            <Button variant="outline" onClick={() => open({ kind: 'refresh', guide })}>{labels.refresh}</Button>
            {guide.include_in_corpus
              ? <Button variant="outline" className="admin-delete" onClick={() => open({ kind: 'remove', guide })}>{labels.remove}</Button>
              : <Button variant="outline" onClick={() => open({ kind: 'activate', guide })}>{labels.activate}</Button>}
          </div></td>
        </tr>)}</tbody>
      </table>
    </div> : <p>{query.trim() ? 'Tidak ada panduan yang cocok.' : 'Belum ada panduan Prydwen.'}</p>)}
    <dialog className="admin-dialog" ref={dialog} aria-labelledby="guide-dialog-title" onClose={() => setAction(null)}
      onCancel={event => { if (saving) event.preventDefault(); }}>
      {action?.kind === 'view' ? <>
        <h2 id="guide-dialog-title">{action.guide.character}</h2>
        {submitError ? <p role="alert" className="error">{submitError}</p>
          : sections === null ? <p role="status">Memuat hasil parser…</p>
            : sections.length === 0 ? <p>Belum ada hasil parser yang bisa ditampilkan.</p>
              : sections.map((section, index) => <details key={index}>
                <summary>{section.title || 'Bagian panduan'}</summary>
                <p className="guide-preview">{section.content}</p>
              </details>)}
        <div className="admin-dialog-actions"><Button variant="outline" onClick={() => dialog.current?.close()}>Tutup</Button></div>
      </> : action && <form onSubmit={submit} aria-busy={saving}>
        <h2 id="guide-dialog-title">{labels[action.kind]}</h2>
        {action.kind === 'import'
          ? <div><label htmlFor="guide-character">Nama karakter</label><input id="guide-character" name="character" maxLength={160} required disabled={saving} /></div>
          : <p>{labels[action.kind]} untuk <strong>{action.guide.character}</strong>?</p>}
        {action.kind === 'remove' && <p>Panduan akan langsung keluar dari hasil pencarian chat. Riwayat parser tetap tersimpan.</p>}
        {submitError && <p role="alert" className="error">{submitError}</p>}
        <div className="admin-dialog-actions">
          <Button type="button" variant="outline" disabled={saving} onClick={() => dialog.current?.close()}>Batal</Button>
          <Button type="submit" disabled={saving}>{saving ? 'Memproses…' : labels[action.kind]}</Button>
        </div>
      </form>}
    </dialog>
  </>;
}
