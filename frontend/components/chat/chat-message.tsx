import type { Message } from '@/types/chat';
import { SourceList } from './source-list';

export function ChatMessage({ message }: { message: Message }) {
  return <article className={`chat-message ${message.role}`} aria-label={message.role === 'user' ? 'Pesan Anda' : 'Jawaban Arcanum'}>
    <p className="message-author">{message.role === 'user' ? 'Anda' : 'Arcanum'}</p>
    <div className="message-content">{message.content}</div>
    {message.role === 'assistant' && <SourceList sources={message.sources ?? []} />}
  </article>;
}
