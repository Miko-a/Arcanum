import Link from 'next/link';
import { CorpusDashboard } from '@/components/admin/corpus-dashboard';
import { catalogInfo, resources } from '@/components/admin/resources';

export default function Admin() {
  return <>
    <header><h1>Pengelolaan data</h1><p>Kelola katalog dan rekomendasi build Genshin Build Advisor.</p></header>
    <CorpusDashboard />
    <ul className="admin-directory">{resources.map(resource => <li key={resource}>
      <Link href={`/admin/${resource}`}>{catalogInfo[resource].title}</Link>
      <p>{catalogInfo[resource].description}</p>
    </li>)}</ul>
  </>;
}
