import Link from 'next/link';
import { Code } from '@/components/code';
import { Install } from '@/components/install';
import { githubUrl } from '@/lib/shared';

const hero = `
from bsonix import Document, Field, Index, connect, field

class Warn(Document, collection="warns"):
    guild: Field[int] = field(index=True)
    user: Field[int]
    warns: Field[int] = field(default=0)

    class Meta:
        indexes = [Index("guild", "user", unique=True)]

await connect(uri, database="app", models=[Warn])

top = await (
    Warn.find(Warn.guild == 1, Warn.warns >= 3)
    .sort(-Warn.warns)
    .limit(10)
    .to_list()
)  # list[Warn]

await Warn.update_one(
    (Warn.guild == 1) & (Warn.user == 2),
    Warn.warns.inc(1),
    upsert=True,
)
`;

const features = [
  {
    title: 'Checked by your type checker',
    text: 'Warn.guild is a query expression, warn.guild an int. Pyright and mypy check every filter, update and constructor without a plugin.',
    code: `Warn.find(Warn.guild == "1")
#                       ^^^ error: "str" is not "int"

Warn.user.push(5)
#         ^^^^ error: push needs a list field`,
  },
  {
    title: 'Writes only what changed',
    text: 'save() tracks assignments and sends one $set with the changed fields, so concurrent updates to other fields survive.',
    code: `warn = await Warn.get(pk)
warn.warns = 0
await warn.save()
# { "$set": { "warns": 0 } }`,
  },
  {
    title: 'Typed aggregation',
    text: 'The output of a pipeline is a declared model. Filters after group() are written against it.',
    code: `rows = await (
    Warn.aggregate()
    .group(PerGuild, by=Warn.guild, total=Sum(Warn.warns))
    .match(PerGuild.total >= 10)
    .to_list()
)  # list[PerGuild]`,
  },
  {
    title: 'Errors you decide on',
    text: 'With errors="quiet", a database outage returns the empty result and is logged. Duplicate keys and validation errors still raise.',
    code: `class Note(Document, errors="quiet"):
    ...

await Note.find(...).to_list()  # [] while Mongo is down
await Note.find_one(...)        # None`,
  },
];

const reads = [
  { name: 'PyMongo (raw dicts)', value: 1 },
  { name: 'bsonix', value: 1.06 },
  { name: 'Beanie', value: 3.9 },
];

export default function HomePage() {
  return (
    <main className="mx-auto w-full max-w-[1120px] px-6">
      <section className="grid items-center gap-12 py-16 md:py-24 lg:grid-cols-[1fr_1.1fr]">
        <div>
          <h1 className="text-4xl font-semibold leading-[1.1] tracking-tight md:text-5xl">
            Typed MongoDB models for async Python.
          </h1>
          <p className="mt-5 max-w-md text-lg leading-relaxed text-fd-muted-foreground">
            An ODM on PyMongo’s native asyncio client. Queries your type checker can read, writes that send only what
            changed, and reads close to raw PyMongo speed.
          </p>
          <div className="mt-8 flex flex-wrap items-center gap-3">
            <Install command="pip install bsonix" />
            <Link
              href="/docs"
              className="inline-flex h-10 items-center rounded-md bg-fd-primary px-4 text-sm font-medium text-fd-primary-foreground transition-opacity hover:opacity-90"
            >
              Read the docs
            </Link>
          </div>
          <p className="mt-6 font-mono text-xs text-fd-muted-foreground">Python 3.12+ · PyMongo 4.13+ · MIT</p>
        </div>
        <Code code={hero} title="models.py" />
      </section>

      <section className="grid gap-px overflow-hidden rounded-lg border bg-fd-border md:grid-cols-2">
        {features.map((feature) => (
          <div key={feature.title} className="flex flex-col gap-4 bg-fd-background p-6 md:p-8">
            <div>
              <h2 className="font-medium">{feature.title}</h2>
              <p className="mt-2 text-sm leading-relaxed text-fd-muted-foreground">{feature.text}</p>
            </div>
            <Code code={feature.code} className="mt-auto" />
          </div>
        ))}
      </section>

      <section className="grid gap-10 py-24 md:grid-cols-[1fr_1.3fr]">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">Close to the driver</h2>
          <p className="mt-3 max-w-sm text-sm leading-relaxed text-fd-muted-foreground">
            Reads wrap the stored document without copying or validating it, and plain fields are read in C. Writes
            validate everything, compiled per model to straight-line code.
          </p>
          <Link href="/docs/performance" className="mt-4 inline-block text-sm text-brand hover:underline">
            How it’s measured
          </Link>
        </div>
        <div>
          <p className="mb-5 font-mono text-xs text-fd-muted-foreground">
            Reading 5,000 documents with 50 fields, relative time
          </p>
          <div className="flex flex-col gap-4">
            {reads.map((row) => (
              <div key={row.name} className="grid grid-cols-[150px_1fr_48px] items-center gap-4 text-sm">
                <span className={row.name === 'bsonix' ? 'font-medium' : 'text-fd-muted-foreground'}>{row.name}</span>
                <div className="h-2 rounded-full bg-fd-muted">
                  <div
                    className={row.name === 'bsonix' ? 'h-full rounded-full bg-brand' : 'h-full rounded-full bg-fd-muted-foreground/40'}
                    style={{ width: `${(row.value / 3.9) * 100}%` }}
                  />
                </div>
                <span className="text-right font-mono text-xs text-fd-muted-foreground">{row.value.toFixed(2)}×</span>
              </div>
            ))}
          </div>
          <p className="mt-5 text-xs text-fd-muted-foreground">
            Local MongoDB 8.0. Writes with full validation are 2.5× faster than Beanie.
          </p>
        </div>
      </section>

      <section className="flex flex-col items-start justify-between gap-6 border-t py-16 md:flex-row md:items-center">
        <div>
          <h2 className="text-xl font-semibold tracking-tight">Start with one model.</h2>
          <p className="mt-2 text-sm text-fd-muted-foreground">The quickstart takes about five minutes.</p>
        </div>
        <div className="flex gap-3">
          <Link
            href="/docs/quickstart"
            className="inline-flex h-10 items-center rounded-md bg-fd-primary px-4 text-sm font-medium text-fd-primary-foreground transition-opacity hover:opacity-90"
          >
            Quickstart
          </Link>
          <a
            href={githubUrl}
            className="inline-flex h-10 items-center rounded-md border px-4 text-sm font-medium transition-colors hover:bg-fd-muted"
          >
            GitHub
          </a>
        </div>
      </section>

      <footer className="flex flex-wrap items-center justify-between gap-4 border-t py-8 text-xs text-fd-muted-foreground">
        <span>MIT licensed</span>
        <nav className="flex gap-5">
          <Link href="/docs" className="hover:text-fd-foreground">Docs</Link>
          <a href={githubUrl} className="hover:text-fd-foreground">GitHub</a>
          <a href={`${githubUrl}/issues`} className="hover:text-fd-foreground">Issues</a>
        </nav>
        <span className="font-mono">bsonix 0.5 · pre-alpha</span>
      </footer>
    </main>
  );
}
