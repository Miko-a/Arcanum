'use client';

import { useEffect, useRef } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Menu, X } from 'lucide-react';
import { Logout } from '@/components/auth/logout';
import { Button } from '@/components/ui/button';
import { catalogInfo, resources } from './resources';

export function AdminShell({ username, children }: { username: string; children: React.ReactNode }) {
  const path = usePathname();
  const drawer = useRef<HTMLDialogElement>(null);
  useEffect(() => { drawer.current?.close(); }, [path]);

  function navigation(mobile = false) {
    return <>
      <header className="admin-brand">
        <div><p className="brand">Arcanum</p><p>Genshin Build Advisor</p></div>
        {mobile && <Button variant="outline" aria-label="Tutup menu admin" onClick={() => drawer.current?.close()}>
          <X size={18} aria-hidden="true" />
        </Button>}
      </header>
      <nav aria-label="Navigasi admin">
        <Link href="/admin" aria-current={path === '/admin' ? 'page' : undefined} onClick={() => drawer.current?.close()}>Ringkasan</Link>
        <p>Katalog dan knowledge</p>
        {resources.map(resource => {
          const href = `/admin/${resource}`;
          return <Link key={resource} href={href} aria-current={path === href ? 'page' : undefined} onClick={() => drawer.current?.close()}>
            {catalogInfo[resource].title}
          </Link>;
        })}
      </nav>
      <footer><p className="identity">{username}</p><Logout /></footer>
    </>;
  }

  return <div className="admin-shell">
    <aside className="admin-sidebar" aria-label="Panel admin">{navigation()}</aside>
    <header className="admin-mobile">
      <Button variant="outline" aria-label="Buka menu admin" aria-haspopup="dialog" onClick={() => drawer.current?.showModal()}>
        <Menu size={18} aria-hidden="true" />
      </Button>
      <span>Arcanum</span>
    </header>
    <dialog className="admin-drawer" ref={drawer} aria-label="Menu admin">
      <div className="admin-sidebar">{navigation(true)}</div>
    </dialog>
    <main className="admin-main">{children}</main>
  </div>;
}
