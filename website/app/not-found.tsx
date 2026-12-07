import { HomeLayout } from 'fumadocs-ui/layouts/home';
import Link from 'next/link';
import { baseOptions } from '@/lib/layout.shared';

export default function NotFound() {
  return (
    <HomeLayout {...baseOptions()} links={[{ text: 'Docs', url: '/docs' }]}>
      <main className="mx-auto flex w-full max-w-[1120px] flex-1 flex-col items-start justify-center gap-4 px-6 py-32">
        <p className="font-mono text-sm text-fd-muted-foreground">404</p>
        <h1 className="text-3xl font-semibold tracking-tight">This page doesn’t exist.</h1>
        <p className="text-fd-muted-foreground">It may have moved when the docs were reorganized.</p>
        <div className="mt-2 flex gap-3">
          <Link
            href="/docs"
            className="inline-flex h-10 items-center rounded-md bg-fd-primary px-4 text-sm font-medium text-fd-primary-foreground transition-opacity hover:opacity-90"
          >
            Docs
          </Link>
          <Link
            href="/"
            className="inline-flex h-10 items-center rounded-md border px-4 text-sm font-medium transition-colors hover:bg-fd-muted"
          >
            Home
          </Link>
        </div>
      </main>
    </HomeLayout>
  );
}
