import { Send } from 'lucide-react';
import { Button } from '@/components/ui/button';

export function ChatInput({ draft, setDraft, busy, submit, inputRef }: {
  draft: string; setDraft: (value: string) => void; busy: boolean; submit: () => void;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
}) {
  return <form className="chat-composer" onSubmit={event => { event.preventDefault(); submit(); }} aria-busy={busy}>
    <label htmlFor="chat-message">Pertanyaan Anda</label>
    <div className="composer-field"><textarea ref={inputRef} id="chat-message" value={draft}
      onChange={event => setDraft(event.target.value)} rows={3} maxLength={4000} disabled={busy}
      placeholder="Tanyakan karakter, senjata, atau artefak..." aria-describedby="composer-help"
      onKeyDown={event => {
        if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); submit(); }
      }} />
      <Button type="submit" disabled={busy || !draft.trim()} aria-label="Kirim pertanyaan"><Send size={18} aria-hidden="true" /></Button>
    </div>
    <p id="composer-help">Enter untuk mengirim, Shift+Enter untuk baris baru. Maksimal 4.000 karakter.</p>
  </form>;
}
