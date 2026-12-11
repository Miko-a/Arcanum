export type ChatSource = { title: string; source: string; url?: string | null };
export type ChatResponse = { answer: string; sources: ChatSource[] };
export type Message = { role: 'user' | 'assistant'; content: string; sources?: ChatSource[] };
export type Conversation = { id: number; title: string; created_at: string; updated_at: string };
export type ConversationDetail = Conversation & { messages: (Message & { id: number })[] };
