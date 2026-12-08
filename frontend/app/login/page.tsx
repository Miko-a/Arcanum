'use client';
import { useState } from 'react';
import Link from 'next/link';
import { Button } from '@/components/ui/button';
import { api } from '@/lib/api';
import type { Identity } from '@/types/auth';

export default function Login() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    setBusy(true); setError('');
    try {
      const user = await api<Identity>('/auth/login', { method: 'POST', body: JSON.stringify({ username: form.get('username'), password: form.get('password') }) });
      window.location.replace(user.role === 'admin' ? '/admin' : '/chat');
    } catch (error) { setError(error instanceof Error ? error.message : 'Login gagal. Coba lagi.'); setBusy(false); }
  }
  return <main className="login"><section className="login-form" aria-labelledby="login-title">
    <header><p className="brand">Arcanum</p><h1 id="login-title">Genshin Build Advisor</h1><p>Masuk untuk melanjutkan.</p></header>
    <form onSubmit={submit} aria-busy={busy}>
      <label htmlFor="username">Username</label><input id="username" name="username" autoComplete="username" required maxLength={100} disabled={busy} />
      <label htmlFor="password">Password</label><input id="password" name="password" type="password" autoComplete="current-password" required maxLength={256} disabled={busy} />
      <div className="feedback" aria-live="polite">{error && <p role="alert" className="error">{error}</p>}</div>
      <Button type="submit" disabled={busy}>{busy ? 'Memeriksa akun...' : 'Masuk'}</Button>
    </form>
    <footer className="account-links">
      <Link href="/register">Daftar akun</Link>
      <Link href="/reset-password">Lupa password?</Link>
    </footer>
  </section></main>;
}
