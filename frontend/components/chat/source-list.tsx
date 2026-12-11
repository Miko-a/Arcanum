import type { ChatSource } from '@/types/chat';

function safeUrl(value?: string | null) {
  if (!value) return undefined;
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) ? url.href : undefined; }
  catch { return undefined; }
}

export function SourceList({ sources }: { sources: ChatSource[] }) {
  if (!sources.length) return null;
  return <section className="chat-sources" aria-label="Sumber jawaban"><h2>Sumber</h2><ul>
    {sources.map((source, index) => {
      const url = safeUrl(source.url);
      const label = `${source.source} · ${source.title}`;
      return <li key={index}>{url ? <a href={url} target="_blank" rel="noopener noreferrer">{label}<span className="sr-only"> (tab baru)</span></a> : label}</li>;
    })}
  </ul></section>;
}
