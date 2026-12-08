'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api, ApiError } from '@/lib/api';
import { Button } from '@/components/ui/button';
import { catalogInfo, type Catalog, type CatalogRecord, type Resource } from './resources';

type Action = { kind: 'create' } | { kind: 'edit' | 'delete'; record: CatalogRecord };
const labels: Record<string, string> = { character_id: 'Karakter', item: 'Item' };
const emptyCatalog: Catalog = { characters: [], weapons: [], artifacts: [], knowledge: [] };

function displayName(records: CatalogRecord[], id: CatalogRecord[string]) {
  return String(records.find(record => record.id === id)?.name ?? id ?? '');
}

function errorMessage(error: unknown, deleting = false) {
  if (error instanceof ApiError) {
    if (error.status === 401) return 'Sesi berakhir. Masuk kembali untuk melanjutkan.';
    if (error.status === 403) return 'Akses admin diperlukan untuk tindakan ini.';
    if (error.status === 404) return 'Data sudah tidak ada. Muat ulang halaman untuk melihat daftar terbaru.';
    if (error.status === 409) return deleting ? 'Data masih dipakai oleh rekomendasi. Ubah atau hapus rekomendasi terkait dulu.' : 'Nama sudah digunakan. Masukkan nama lain.';
    if (error.status === 422) return 'Periksa isian dan pastikan referensi katalog masih tersedia.';
    if (error.status === 0) return error.message;
  }
  return 'Permintaan gagal. Silakan coba lagi.';
}

export function CatalogPage({ resource }: { resource: Resource }) {
  const info = catalogInfo[resource];
  const endpoint = `/admin/${resource}`;
  const [catalog, setCatalog] = useState<Catalog>(emptyCatalog);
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
      const options = { signal };
      const rows = api<CatalogRecord[]>(endpoint, options);
      if (resource === 'knowledge') {
        const [knowledge, characters, weapons, artifacts] = await Promise.all([
          rows, api<CatalogRecord[]>('/admin/characters', options),
          api<CatalogRecord[]>('/admin/weapons', options), api<CatalogRecord[]>('/admin/artifacts', options),
        ]);
        if (!signal?.aborted) setCatalog({ knowledge, characters, weapons, artifacts });
      } else {
        const records = await rows;
        if (!signal?.aborted) setCatalog({ ...emptyCatalog, [resource]: records });
      }
    } catch (error) {
      if (!signal?.aborted) setLoadError(errorMessage(error));
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [endpoint, resource]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    if (action && !dialog.current?.open) dialog.current?.showModal();
  }, [action]);

  function cell(record: CatalogRecord, column: string) {
    if (column === 'character_id') return displayName(catalog.characters, record.character_id);
    if (column === 'item') return record.weapon_id != null
      ? displayName(catalog.weapons, record.weapon_id)
      : displayName(catalog.artifacts, record.artifact_id);
    return String(record[column] ?? '');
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
        setCatalog(previous => ({ ...previous, [resource]: previous[resource].filter(row => row.id !== action.record.id) }));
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
        if (resource === 'knowledge') {
          const [kind, id] = String(form.get('item') ?? '').split(':');
          body.character_id = Number(form.get('character_id'));
          body.weapon_id = kind === 'weapon' ? Number(id) : null;
          body.artifact_id = kind === 'artifact' ? Number(id) : null;
        }
        const saved = await api<CatalogRecord>(target, { method: action.kind === 'create' ? 'POST' : 'PUT', body: JSON.stringify(body) });
        setCatalog(previous => ({ ...previous, [resource]: [...previous[resource].filter(row => row.id !== saved.id), saved] }));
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

  const rows = catalog[resource];
  const query = search.trim().toLowerCase();
  const shown = rows.filter(row => info.columns.some(column => cell(row, column).toLowerCase().includes(query)))
    .sort((left, right) => resource === 'knowledge'
      ? cell(left, 'character_id').localeCompare(cell(right, 'character_id')) || Number(left.rank) - Number(right.rank)
      : String(left.name).localeCompare(String(right.name)));
  const selected = action && action.kind !== 'create' ? action.record : undefined;
  const needsCatalog = resource === 'knowledge' && (!catalog.characters.length || (!catalog.weapons.length && !catalog.artifacts.length));

  return <>
    <header><h1>{info.title}</h1><p>{info.description}</p></header>
    <div className="admin-toolbar">
      <div><label htmlFor="catalog-search">Cari {info.singular}</label><input id="catalog-search" type="search" value={search} onChange={event => setSearch(event.target.value)} disabled={loading || !!loadError} /></div>
      <Button ref={addButton} onClick={() => open({ kind: 'create' })} disabled={loading || !!loadError || needsCatalog}>Tambah {info.singular}</Button>
    </div>
    <p className="admin-feedback" role="status">{loading ? 'Memuat data katalog...' : feedback}</p>
    {loadError && <div><p role="alert" className="error">{loadError}</p><Button variant="outline" onClick={() => void load()}>Muat ulang</Button></div>}
    {!loading && !loadError && (shown.length ? (
      <div className="admin-table-wrap" tabIndex={0} role="region" aria-label={`Tabel ${info.title}`}>
        <table aria-label={info.title}>
          <thead><tr>{info.columns.map(column => <th key={column} scope="col">{info.fields.find(field => field.key === column)?.label ?? labels[column]}</th>)}<th scope="col">Tindakan</th></tr></thead>
          <tbody>{shown.map(record => <tr key={record.id}>
            {info.columns.map((column, index) => {
              const value = cell(record, column) || '·';
              return index === 0 ? <th key={column} scope="row">{value}</th> : <td key={column} className={column === 'element' ? `element-${value.toLowerCase()}` : undefined}>{value}</td>;
            })}
            <td><div className="admin-row-actions">
              <Button variant="outline" aria-label={`Edit ${cell(record, info.columns[0])}`} onClick={() => open({ kind: 'edit', record })}>Edit</Button>
              <Button variant="outline" className="admin-delete" aria-label={`Hapus ${cell(record, info.columns[0])}`} onClick={() => open({ kind: 'delete', record })}>Hapus</Button>
            </div></td>
          </tr>)}</tbody>
        </table>
      </div>
    ) : <div className="admin-empty">
      <h2>{query ? 'Tidak ada hasil pencarian' : `Belum ada ${info.singular}`}</h2>
      {query ? <p>Coba kata kunci lain atau kosongkan pencarian.</p> : <p>{needsCatalog
        ? <>Tambahkan <Link href="/admin/characters">karakter</Link> dan setidaknya satu <Link href="/admin/weapons">senjata</Link> atau <Link href="/admin/artifacts">set artefak</Link> terlebih dahulu.</>
        : `Gunakan tombol Tambah ${info.singular} untuk mengisi katalog.`}</p>}
    </div>)}
    <dialog ref={dialog} className="admin-dialog" aria-labelledby="catalog-dialog-title" onClose={() => setAction(null)}
      onCancel={event => { if (saving) event.preventDefault(); }}>
      {action && <form onSubmit={submit} aria-busy={saving}>
        <h2 id="catalog-dialog-title">{action.kind === 'delete' ? 'Hapus' : action.kind === 'edit' ? 'Edit' : 'Tambah'} {info.singular}</h2>
        {action.kind === 'delete' && selected ? <p>Hapus data <strong>{cell(selected, info.columns[0])}</strong>{resource === 'knowledge' && ` untuk ${cell(selected, 'item')}`}? Data yang dihapus tidak bisa dikembalikan dari halaman ini.</p> : null}
        {action.kind !== 'delete' && <fieldset disabled={saving}>
          {resource === 'knowledge' && <>
            <label htmlFor="record-character">Karakter</label>
            <select id="record-character" name="character_id" defaultValue={selected?.character_id ?? ''} required>
              <option value="" disabled>Pilih karakter</option>
              {catalog.characters.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
            </select>
            <label htmlFor="record-item">Item rekomendasi</label>
            <select id="record-item" name="item" defaultValue={selected ? selected.weapon_id != null ? `weapon:${selected.weapon_id}` : `artifact:${selected.artifact_id}` : ''} required>
              <option value="" disabled>Pilih senjata atau set artefak</option>
              <optgroup label="Senjata">{catalog.weapons.map(row => <option key={row.id} value={`weapon:${row.id}`}>{row.name}</option>)}</optgroup>
              <optgroup label="Artefak">{catalog.artifacts.map(row => <option key={row.id} value={`artifact:${row.id}`}>{row.name}</option>)}</optgroup>
            </select>
          </>}
          {info.fields.map(field => {
            const attributes = { id: `record-${field.key}`, name: field.key, required: field.required, defaultValue: selected?.[field.key] ?? '' };
            return <div key={field.key}><label htmlFor={attributes.id}>{field.label}</label>
              {field.type === 'textarea' ? <textarea {...attributes} rows={3} maxLength={4000} />
                : field.type === 'select' ? <select {...attributes}><option value="" disabled>Pilih {field.label.toLowerCase()}</option>
                  {field.options?.map(option => <option key={option}>{option}</option>)}</select>
                  : field.type === 'number' ? <input {...attributes} type="number" min={1} max={field.max} step={1} />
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
