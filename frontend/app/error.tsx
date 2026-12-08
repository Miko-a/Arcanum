'use client';
import { Button } from '@/components/ui/button';
export default function ErrorPage({ retry }: { retry: () => void }) {
  return <main className="login"><section><h1>Sesi belum dapat diperiksa</h1><p role="alert">Pastikan server tersedia, lalu coba lagi.</p><Button onClick={retry}>Coba lagi</Button></section></main>;
}
