import { notFound } from 'next/navigation';
import { CatalogPage } from '@/components/admin/catalog-page';
import { KnowledgePage } from '@/components/admin/knowledge-page';
import { resources } from '@/components/admin/resources';

export default async function AdminResource({ params }: { params: Promise<{ resource: string }> }) {
  const { resource } = await params;
  const entry = resources.find(value => value === resource);
  if (!entry) notFound();
  if (entry === 'knowledge') return <KnowledgePage />;
  return <CatalogPage key={entry} resource={entry} />;
}
