'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { catalogInfo, type CatalogRecord, type CatalogResource } from './resources';

type Action = { kind: 'create' } | { kind: 'edit' | 'delete'; record: CatalogRecord };

function errorMessage(error: unknown, deleting = false) {
  if (error instanceof ApiError) {
    if (error.status === 401) return 'Sesi berakhir. Masuk kembali untuk melanjutkan.';
    if (error.status === 403) return 'Akses admin diperlukan untuk tindakan ini.';
    if (error.status === 404) return 'Data sudah tidak ada. Muat ulang halaman untuk melihat daftar terbaru.';
    if (error.status === 409) return error.detail ?? (deleting ? 'Data masih dirujuk.' : 'Nama atau varian sudah digunakan.');
    if (error.status === 422) return 'Periksa isian dan pastikan referensi katalog masih tersedia.';
    if (error.status === 0) return error.message;
  }
  return 'Permintaan gagal. Silakan coba lagi.';
}

export function CatalogPage({ resource }: { resource: CatalogResource }) {
  const info = catalogInfo[resource];
  const endpoint = `/admin/${resource}`;
  const [rows, setRows] = useState<CatalogRecord[]>([]);
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [feedback, setFeedback] = useState('');
  const [action, setAction] = useState<Action | null>(null);
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const addButton = useRef<HTMLButtonElement>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setLoadError('');
    try {
      const records = await api<CatalogRecord[]>(endpoint, { signal });
      if (!signal?.aborted) setRows(records);
    } catch (error) {
      if (!signal?.aborted) setLoadError(errorMessage(error));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [endpoint]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    if (action && !dialog.current?.open) dialog.current?.showModal();
  }, [action]);

  function cell(record: CatalogRecord, column: string) {
    return String(record[column] ?? '');
  }

  function recordName(record: CatalogRecord) {
    const name = cell(record, info.columns[0]);
    return resource === 'weapons' && record.dupe_alias ? `${name} (${record.dupe_alias})` : name;
  }

  function open(next: Action) {
    setFeedback('');
    setFormError('');
    setAction(next);
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!action || saving) return;
    const form = new FormData(event.currentTarget);
    const target = action.kind === 'create' ? endpoint : `${endpoint}/${action.record.id}`;
    setSaving(true);
    setFormError('');
    try {
      if (action.kind === 'delete') {
        await api(target, { method: 'DELETE' });
        setRows(previous => previous.filter(row => row.id !== action.record.id));
        setFeedback('Data berhasil dihapus.');
      } else {
        const body: Record<string, string | number | null> = {};
        for (const field of info.fields) {
          const value = String(form.get(field.key) ?? '').trim();
          if (field.required && !value) {
            setFormError(`Isi ${field.label.toLowerCase()} terlebih dahulu.`);
            return;
          }
          body[field.key] = field.type === 'number' ? Number(value) : value;
        }
        const saved = await api<CatalogRecord>(target, { method: action.kind === 'create' ? 'POST' : 'PUT', body: JSON.stringify(body) });
        setRows(previous => [...previous.filter(row => row.id !== saved.id), saved]);
        setFeedback(action.kind === 'create' ? 'Data berhasil ditambahkan.' : 'Perubahan berhasil disimpan.');
      }
      dialog.current?.close();
      if (action.kind === 'delete') addButton.current?.focus();
    } catch (error) {
      setFormError(errorMessage(error, action.kind === 'delete'));
    } finally {
      setSaving(false);
    }
  }

  const query = search.trim().toLowerCase();
  const shown = rows.filter(row => info.columns.some(column => cell(row, column).toLowerCase().includes(query)))
    .sort((left, right) => String(left.name).localeCompare(String(right.name)));
  const selected = action && action.kind !== 'create' ? action.record : undefined;

  return <>
    <header><h1>{info.title}</h1><p>{info.description}</p></header>
    <div className="admin-toolbar">
      <div><label htmlFor="catalog-search">Cari {info.singular}</label><input id="catalog-search" type="search" value={search} onChange={event => setSearch(event.target.value)} disabled={loading || !!loadError} /></div>
      <Button ref={addButton} onClick={() => open({ kind: 'create' })} disabled={loading || !!loadError}>Tambah {info.singular}</Button>
    </div>
    <p className="admin-feedback" role="status">{loading ? 'Memuat data katalog...' : feedback}</p>
    {loadError && <div><p role="alert" className="error">{loadError}</p><Button variant="outline" onClick={() => void load()}>Muat ulang</Button></div>}
    {!loading && !loadError && (shown.length ? (
      <div className="admin-table-wrap" tabIndex={0} role="region" aria-label={`Tabel ${info.title}`}>
        <table className="admin-catalog-table" data-resource={resource} aria-label={info.title}>
          <colgroup>
            {info.columns.map(column => <col key={column} data-column={column} />)}
            <col data-column="actions" />
          </colgroup>
          <thead><tr>{info.columns.map(column => <th key={column} scope="col">{info.fields.find(field => field.key === column)?.label}</th>)}<th scope="col">Tindakan</th></tr></thead>
          <tbody>{shown.map(record => <tr key={record.id}>
            {info.columns.map((column, index) => {
              const value = cell(record, column) || '·';
              return index === 0 ? <th key={column} scope="row">{value}</th> : <td key={column} data-column={column} className={column === 'element' ? `element-${value.toLowerCase()}` : undefined}>{value}</td>;
            })}
            <td><div className="admin-row-actions">
              <Button variant="outline" aria-label={`Edit ${recordName(record)}`} onClick={() => open({ kind: 'edit', record })}>Edit</Button>
              <Button variant="outline" className="admin-delete" aria-label={`Hapus ${recordName(record)}`} onClick={() => open({ kind: 'delete', record })}>Hapus</Button>
            </div></td>
          </tr>)}</tbody>
        </table>
      </div>
    ) : <div className="admin-empty">
      <h2>{query ? 'Tidak ada hasil pencarian' : `Belum ada ${info.singular}`}</h2>
      {query ? <p>Coba kata kunci lain atau kosongkan pencarian.</p> : <p>Gunakan tombol Tambah {info.singular} untuk mengisi katalog.</p>}
    </div>)}
    <dialog ref={dialog} className="admin-dialog" aria-labelledby="catalog-dialog-title" onClose={() => setAction(null)}
      onCancel={event => { if (saving) event.preventDefault(); }}>
      {action && <form onSubmit={submit} aria-busy={saving}>
        <h2 id="catalog-dialog-title">{action.kind === 'delete' ? 'Hapus' : action.kind === 'edit' ? 'Edit' : 'Tambah'} {info.singular}</h2>
        {action.kind === 'delete' && selected ? <p>Hapus data <strong>{recordName(selected)}</strong>? Data yang dihapus tidak bisa dikembalikan dari halaman ini.</p> : null}
        {action.kind !== 'delete' && <fieldset disabled={saving}>
          {info.fields.map(field => {
            const attributes = { id: `record-${field.key}`, name: field.key, required: field.required, defaultValue: selected?.[field.key] ?? '' };
            return <div key={field.key}><label htmlFor={attributes.id}>{field.label}</label>
              {field.type === 'textarea' ? <textarea {...attributes} rows={3} maxLength={4000} />
                : field.type === 'select' ? <select {...attributes}><option value="" disabled>Pilih {field.label.toLowerCase()}</option>
                  {field.options?.map(option => <option key={option}>{option}</option>)}</select>
                  : field.type === 'number' ? <input {...attributes} type="number" min={field.min ?? 1} max={field.max} step={1} />
                    : <input {...attributes} maxLength={field.max} />}</div>;
          })}
        </fieldset>}
        {formError && <p className="error admin-form-error" role="alert">{formError}</p>}
        <div className="admin-dialog-actions">
          <Button type="button" variant="outline" disabled={saving} onClick={() => dialog.current?.close()}>Batal</Button>
          <Button type="submit" className={action.kind === 'delete' ? 'admin-danger' : undefined} disabled={saving}>
            {saving ? 'Memproses...' : action.kind === 'delete' ? 'Hapus data' : 'Simpan'}
          </Button>
        </div>
      </form>}
    </dialog>
  </>;
}
