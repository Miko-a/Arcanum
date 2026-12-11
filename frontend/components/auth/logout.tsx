'use client';
import { useState } from 'react';
import { LogOut } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { api } from '@/lib/api';
export function Logout() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function logout() {
    setBusy(true); setError('');
    try { await api('/auth/logout', { method: 'POST' }); window.location.replace('/login'); }
    catch { setError('Gagal keluar. Coba lagi.'); setBusy(false); }
  }
  return <><Button variant="outline" disabled={busy} onClick={logout}><LogOut size={16} aria-hidden="true" />{busy ? 'Mengakhiri sesi...' : 'Keluar'}</Button>{error && <p role="alert" className="error">{error}</p>}</>;
}
