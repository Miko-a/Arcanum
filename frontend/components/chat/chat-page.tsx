'use client';
import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { api, ApiError } from '@/lib/api';
import { Button } from '@/components/ui/button';
import type { Identity } from '@/types/auth';
import type { ChatResponse, Conversation, ConversationDetail, Message } from '@/types/chat';
import { ChatSidebar } from './chat-sidebar';
import { ChatMessage } from './chat-message';
import { ChatInput } from './chat-input';

function errorStatus(error: unknown) {
  return error instanceof ApiError ? error.status : 0;
}

export function ChatPage({ user, conversationId }: { user: Identity; conversationId?: number }) {
  const router = useRouter();
  const [messages, setMessages] = useState<Message[]>([]);
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [history, setHistory] = useState<Conversation[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState(false);
  const [historyVersion, setHistoryVersion] = useState(0);
  const [detailLoading, setDetailLoading] = useState(conversationId !== undefined);
  const [detailError, setDetailError] = useState<number | null>(null);
  const [detailVersion, setDetailVersion] = useState(0);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const [action, setAction] = useState<'create' | 'delete' | null>(null);
  const [deleteError, setDeleteError] = useState('');
  const operation = useRef(false);
  const currentId = useRef(conversationId);
  const controller = useRef<AbortController | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const deleteDialog = useRef<HTMLDialogElement>(null);
  const busy = !!pending || action !== null;
  const title = history.find(row => row.id === conversationId)?.title ?? conversation?.title;

  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => { end.current?.scrollIntoView({ block: 'nearest' }); }, [messages, pending, error]);
  useEffect(() => {
    if (conversationId !== undefined && !detailLoading && detailError === null) input.current?.focus();
  }, [conversationId, detailLoading, detailError]);

  useEffect(() => {
    const request = new AbortController();
    api<Conversation[]>('/conversations', { signal: request.signal }).then(rows => {
      if (request.signal.aborted) return;
      setHistory(rows);
      setHistoryError(false);
    }).catch(failure => {
      if (request.signal.aborted) return;
      if (errorStatus(failure) === 401) window.location.replace('/login');
      else setHistoryError(true);
    }).finally(() => { if (!request.signal.aborted) setHistoryLoading(false); });
    return () => request.abort();
  }, [historyVersion]);

  useEffect(() => {
    if (conversationId === undefined) return;
    const request = new AbortController();
    api<ConversationDetail>(`/conversations/${conversationId}`, { signal: request.signal }).then(detail => {
      if (request.signal.aborted) return;
      setConversation(detail);
      setMessages(detail.messages);
    }).catch(failure => {
      if (request.signal.aborted) return;
      if (errorStatus(failure) === 401) window.location.replace('/login');
      else setDetailError(errorStatus(failure));
    }).finally(() => { if (!request.signal.aborted) setDetailLoading(false); });
    return () => request.abort();
  }, [conversationId, detailVersion]);

  function refreshHistory() {
    setHistoryLoading(true);
    setHistoryError(false);
    setHistoryVersion(version => version + 1);
  }

  async function send() {
    const message = draft.trim();
    if (!message || message.length > 4000 || operation.current || detailLoading || detailError !== null) return;
    operation.current = true;
    setPending(message); setError(''); setDraft('');
    const request = new AbortController(); controller.current = request;
    const timeout = window.setTimeout(() => request.abort(), 75000);
    let navigating = false;
    try {
      if (currentId.current === undefined) {
        const created = await api<Conversation>('/conversations', { method: 'POST', signal: request.signal });
        currentId.current = created.id;
        refreshHistory();
      }
      const response = await api<ChatResponse>('/chat', {
        method: 'POST', body: JSON.stringify({ message, conversation_id: currentId.current }), signal: request.signal,
      });
      if (typeof response.answer !== 'string' || !response.answer.trim() || !Array.isArray(response.sources)) throw new Error('invalid response');
      if (conversationId === undefined) {
        navigating = true;
        router.replace(`/chat/${currentId.current}`);
      } else {
        setMessages(previous => [...previous, { role: 'user', content: message }, { role: 'assistant', content: response.answer, sources: response.sources }]);
        refreshHistory();
      }
    } catch (failure) {
      const status = errorStatus(failure);
      if (status === 401) { window.location.replace('/login'); return; }
      if (status === 404) {
        if (conversationId === undefined) currentId.current = undefined;
        else setDetailError(404);
        refreshHistory();
      }
      setError(status === 404 ? 'Percakapan sudah tidak tersedia. Mulai chat baru.'
        : status === 503 ? 'Layanan RAG belum dikonfigurasi atau belum siap. Hubungi pengelola aplikasi.'
          : status === 504 || request.signal.aborted ? 'Jawaban terlalu lama diproses. Silakan kirim ulang pertanyaan.'
            : 'Jawaban belum dapat dimuat. Periksa koneksi lalu kirim ulang pertanyaan.');
      setDraft(message);
    } finally {
      clearTimeout(timeout);
      if (!navigating) {
        operation.current = false;
        setPending('');
        requestAnimationFrame(() => input.current?.focus());
      }
    }
  }

  async function changeConversation(kind: 'create' | 'delete') {
    if (operation.current) return;
    operation.current = true;
    setAction(kind);
    setError('');
    setDeleteError('');
    try {
      if (kind === 'create') {
        const created = await api<Conversation>('/conversations', { method: 'POST' });
        router.push(`/chat/${created.id}`);
      } else {
        await api(`/conversations/${conversationId}`, { method: 'DELETE' });
        deleteDialog.current?.close();
        router.replace('/chat');
      }
    } catch (failure) {
      const status = errorStatus(failure);
      if (status === 401) window.location.replace('/login');
      else if (kind === 'delete' && status === 404) {
        deleteDialog.current?.close();
        router.replace('/chat');
        return;
      } else if (kind === 'delete') setDeleteError('Percakapan gagal dihapus. Coba lagi.');
      else setError('Chat baru gagal dibuat. Coba lagi.');
      setAction(null);
      operation.current = false;
    }
  }

  const showDetail = detailError === null;
  const showComposer = showDetail && !detailLoading;
  return <div className="chat-app"><ChatSidebar user={user} newChat={() => void changeConversation('create')} busy={busy}
    conversations={history} activeId={conversationId} loading={historyLoading} error={historyError} retry={refreshHistory} />
    <main className="chat-main"><header className="chat-heading chat-detail-heading">
      <div><h1>Genshin Build Advisor</h1><p>{showDetail && title ? title : 'Rekomendasi berdasarkan knowledge yang tersedia.'}</p></div>
      {conversation && showDetail && <Button variant="outline" disabled={busy} onClick={() => {
        setDeleteError('');
        deleteDialog.current?.showModal();
      }}>Hapus chat</Button>}
    </header>
      <div className="chat-scroll"><div className="chat-thread">
        {detailLoading && <p role="status">Memuat percakapan...</p>}
        {detailError !== null && <section className="chat-empty">
          <h2>{detailError === 404 ? 'Percakapan tidak ditemukan' : 'Percakapan gagal dimuat'}</h2>
          {detailError === 404 ? <p>Pilih percakapan dari riwayat atau mulai chat baru.</p>
            : <Button variant="outline" onClick={() => { setDetailLoading(true); setDetailError(null); setDetailVersion(version => version + 1); }}>Muat ulang percakapan</Button>}
        </section>}
        {showComposer && !messages.length && !pending && <section className="chat-empty"><h2>Build apa yang ingin kamu bahas?</h2><p>Tanyakan karakter, senjata, artefak, atau rekomendasi build. Sertakan nama karakter dan role yang dituju.</p></section>}
        {showComposer && <div role="log" aria-label="Percakapan" aria-live="polite" aria-relevant="additions">
          {messages.map((message, index) => <ChatMessage key={index} message={message} />)}
          {pending && <ChatMessage message={{ role: 'user', content: pending }} />}
        </div>}
        {pending && <p role="status">Mencari referensi dan menyusun jawaban...</p>}
        {action === 'create' && <p role="status">Membuat chat baru...</p>}
        {error && <p className="error chat-error" role="alert">{error}</p>}
        <div ref={end} />
      </div></div>
      {showComposer && <div className="composer-wrap"><ChatInput draft={draft} setDraft={setDraft} busy={busy} submit={send} inputRef={input} />
        <p className="chat-footnote">Riwayat disimpan di akunmu. RAG memproses setiap pertanyaan secara mandiri.</p></div>}
    </main>
    <dialog className="chat-delete-dialog" ref={deleteDialog} aria-labelledby="chat-delete-title"
      onCancel={event => { if (action === 'delete') event.preventDefault(); }}>
      <h2 id="chat-delete-title">Hapus percakapan?</h2>
      <p>Semua pesan dalam percakapan ini akan dihapus.</p>
      {deleteError && <p role="alert" className="error">{deleteError}</p>}
      <div>
        <Button variant="outline" disabled={busy} onClick={() => deleteDialog.current?.close()}>Batal</Button>
        <Button className="chat-delete-confirm" disabled={busy} onClick={() => void changeConversation('delete')}>
          {action === 'delete' ? 'Menghapus...' : 'Hapus percakapan'}
        </Button>
      </div>
    </dialog>
  </div>;
}
