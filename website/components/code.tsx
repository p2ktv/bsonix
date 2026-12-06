import { highlight } from 'fumadocs-core/highlight';
import { cn } from '@/lib/cn';

export async function Code({
  code,
  lang = 'python',
  title,
  className,
}: {
  code: string;
  lang?: string;
  title?: string;
  className?: string;
}) {
  const rendered = await highlight(code.trim(), {
    lang,
    themes: { light: 'github-light', dark: 'github-dark-default' },
    defaultColor: false,
    components: {
      pre: (props) => <pre {...props} className="overflow-x-auto p-4 text-[13px] leading-6" />,
    },
  });

  return (
    <div className={cn('overflow-hidden rounded-lg border bg-fd-card', className)}>
      {title && (
        <div className="border-b px-4 py-2 font-mono text-xs text-fd-muted-foreground">{title}</div>
      )}
      <div className="[&_.shiki]:!bg-transparent [&_span]:text-(--shiki-light) dark:[&_span]:text-(--shiki-dark)">
        {rendered}
      </div>
    </div>
  );
}
