import { useRef } from 'react';
import Link from 'next/link';
import { Menu, Plus, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Logout } from '@/components/auth/logout';
import type { Identity } from '@/types/auth';
import type { Conversation } from '@/types/chat';

export function ChatSidebar({ user, newChat, busy, conversations, activeId, loading, error, retry }: {
  user: Identity; newChat: () => void; busy: boolean; conversations: Conversation[];
  activeId?: number; loading: boolean; error: boolean; retry: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const today = new Date().toDateString();
  const groups = { 'Hari ini': [] as Conversation[], Sebelumnya: [] as Conversation[] };
  for (const conversation of conversations) {
    groups[new Date(conversation.updated_at).toDateString() === today ? 'Hari ini' : 'Sebelumnya'].push(conversation);
  }

  function content(mobile = false) {
    return <><header><p className="brand">Arcanum</p><p>Genshin Build Advisor</p>
      {mobile && <Button variant="outline" aria-label="Tutup menu" onClick={() => dialog.current?.close()}><X size={18} aria-hidden="true" /></Button>}
    </header><nav className="chat-history" aria-label="Riwayat percakapan">
      <Button variant="outline" disabled={busy} onClick={() => { newChat(); dialog.current?.close(); }}><Plus size={18} aria-hidden="true" />Chat baru</Button>
      {loading && <p className="history-note" aria-live="polite">Memuat riwayat...</p>}
      {error && <><p className="history-note error" role="alert">Riwayat gagal dimuat.</p><Button variant="outline" onClick={retry}>Muat ulang riwayat</Button></>}
      {!loading && !error && !conversations.length && <p className="history-note">Belum ada percakapan. Mulai chat untuk menyimpan riwayat.</p>}
      {Object.entries(groups).map(([label, rows]) => rows.length > 0 && <section className="history-group" aria-label={label} key={label}>
        <p>{label}</p>
        <ul>{rows.map(row => <li key={row.id}>
          <Link href={`/chat/${row.id}`} prefetch={false} aria-current={row.id === activeId ? 'page' : undefined}
            aria-disabled={busy || undefined} title={row.title}
            onClick={event => { if (busy) event.preventDefault(); else dialog.current?.close(); }}>
            {row.title}
          </Link>
        </li>)}</ul>
      </section>)}
    </nav>
      <footer><p className="identity">{user.username}</p><Logout /></footer></>;
  }
  return <><aside className="chat-sidebar" aria-label="Akun dan percakapan">{content()}</aside>
    <div className="chat-mobile-bar"><Button variant="outline" aria-label="Buka menu" aria-haspopup="dialog" onClick={() => dialog.current?.showModal()}><Menu size={18} aria-hidden="true" /></Button><span>Arcanum</span></div>
    <dialog ref={dialog} className="chat-drawer" aria-label="Menu akun dan percakapan" onClick={event => { if (event.target === event.currentTarget) dialog.current?.close(); }}>
      <div className="drawer-content">{content(true)}</div>
    </dialog></>;
}
