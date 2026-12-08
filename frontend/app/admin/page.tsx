import Link from 'next/link';
import { catalogInfo, resources } from '@/components/admin/resources';

export default function Admin() {
  return <>
    <header><h1>Pengelolaan data</h1><p>Kelola katalog dan rekomendasi build Genshin Build Advisor.</p></header>
    <ul className="admin-directory">{resources.map(resource => <li key={resource}>
      <Link href={`/admin/${resource}`}>{catalogInfo[resource].title}</Link>
      <p>{catalogInfo[resource].description}</p>
    </li>)}</ul>
  </>;
}
