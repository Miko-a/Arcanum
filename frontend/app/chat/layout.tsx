import { requireIdentity } from '@/lib/auth';
export default async function Layout({ children }: { children: React.ReactNode }) {
  await requireIdentity();
  return children;
}
