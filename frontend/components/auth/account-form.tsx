'use client';

import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { api, ApiError } from '@/lib/api';

type Result = { username: string; recovery_code: string };

export function AccountForm({ mode }: { mode: 'register' | 'reset-password' }) {
  const registering = mode === 'register';
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<Result | null>(null);
  const code = useRef<HTMLInputElement>(null);

  useEffect(() => { setReady(true); }, []);
  useEffect(() => { if (result) code.current?.focus(); }, [result]);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready || busy) return;
    const form = new FormData(event.currentTarget);
    const password = String(form.get('password'));
    if (password !== form.get('confirm')) {
      setError('Konfirmasi password belum sama.');
      return;
    }
    const body = {
      username: String(form.get('username')).trim(),
      password,
      ...(!registering && { recovery_code: String(form.get('recovery_code')).trim() }),
    };
    setBusy(true);
    setError('');
    try {
      setResult(await api<Result>(`/auth/${mode}`, { method: 'POST', body: JSON.stringify(body) }));
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) setError('Username sudah dipakai. Pilih nama lain.');
      else if (failure instanceof ApiError && failure.status === 401) setError('Username atau kode pemulihan salah.');
      else if (failure instanceof ApiError && failure.status === 422) setError('Periksa format isian lalu coba lagi.');
      else setError(failure instanceof Error ? failure.message : 'Permintaan gagal. Coba lagi.');
    } finally {
      setBusy(false);
    }
  }

  return <main className="login"><section className="login-form" aria-labelledby="account-title">
    <header>
      <p className="brand">Arcanum</p>
      <h1 id="account-title">{result ? (registering ? 'Akun berhasil dibuat' : 'Password berhasil diubah') : (registering ? 'Daftar akun' : 'Reset password')}</h1>
      {result ? <p role="status">Simpan kode pemulihan untuk akun <strong>{result.username}</strong>. Kode ini hanya ditampilkan sekarang.</p>
        : <p>{registering ? 'Buat akun untuk menggunakan chat.' : 'Masukkan username dan kode pemulihan akunmu.'}</p>}
    </header>
    {result ? <>
      <label htmlFor="new-recovery-code">{registering ? 'Kode pemulihan' : 'Kode pemulihan baru'}</label>
      <input id="new-recovery-code" ref={code} value={result.recovery_code} readOnly spellCheck={false} autoComplete="off" onFocus={event => event.currentTarget.select()} />
      {!registering && <p className="account-hint">Kode sebelumnya sudah tidak berlaku. Masuk lagi dengan password baru.</p>}
    </> : <form method="post" onSubmit={submit} aria-busy={busy}>
      <fieldset disabled={!ready || busy}>
        <label htmlFor="account-username">Username</label>
        <input id="account-username" name="username" autoComplete="username" required
          minLength={registering ? 3 : undefined} maxLength={registering ? 40 : 100}
          aria-describedby={registering ? 'username-hint' : undefined} />
        {registering && <p className="account-hint" id="username-hint">3–40 karakter. Awali dengan huruf atau angka. Titik, garis bawah, dan tanda hubung boleh dipakai.</p>}
        {!registering && <>
          <label htmlFor="recovery-code">Kode pemulihan</label>
          <input id="recovery-code" name="recovery_code" type="password" autoComplete="off" spellCheck={false} required maxLength={100} />
        </>}
        <label htmlFor="account-password">{registering ? 'Password' : 'Password baru'}</label>
        <input id="account-password" name="password" type="password" autoComplete="new-password" required minLength={12} maxLength={256}
          aria-describedby="new-password-hint" />
        <p className="account-hint" id="new-password-hint">Minimal 12 karakter.</p>
        <label htmlFor="confirm-password">Konfirmasi password</label>
        <input id="confirm-password" name="confirm" type="password" autoComplete="new-password" required maxLength={256} />
      </fieldset>
      <div className="feedback">{error && <p className="error" role="alert">{error}</p>}</div>
      <Button type="submit" disabled={!ready || busy}>{busy ? 'Memproses...' : registering ? 'Buat akun' : 'Simpan password baru'}</Button>
    </form>}
    <footer className="account-links"><Link href="/login">Kembali ke login</Link></footer>
  </section></main>;
}
