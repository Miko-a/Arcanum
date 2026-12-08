import { notFound } from 'next/navigation';
import { CatalogPage } from '@/components/admin/catalog-page';
import { resources, type Resource } from '@/components/admin/resources';

export default async function AdminResource({ params }: { params: Promise<{ resource: string }> }) {
  const { resource } = await params;
  if (!resources.some(value => value === resource)) notFound();
  return <CatalogPage key={resource} resource={resource as Resource} />;
}
