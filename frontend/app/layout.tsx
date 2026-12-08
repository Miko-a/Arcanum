import type { Metadata } from 'next';
import './globals.css';
export const metadata: Metadata = { title: 'Arcanum | Genshin Build Advisor', description: 'Genshin Build Advisor' };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="id"><body>{children}</body></html>;
}
