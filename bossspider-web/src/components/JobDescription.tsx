import { useMemo } from 'react';
import { useAppTranslation } from '../i18n';

type DescriptionSection = {
  title: string;
  items: string[];
};

const HEADING_LABELS: Record<string, string> = {
  岗位职责: '岗位职责',
  工作职责: '岗位职责',
  职位描述: '岗位职责',
  工作内容: '岗位职责',
  职责描述: '岗位职责',
  核心职责: '岗位职责',
  任职要求: '任职要求',
  岗位要求: '任职要求',
  任职资格: '任职要求',
  任职条件: '任职要求',
  职位要求: '任职要求',
  加分项: '加分项',
  优先条件: '加分项',
  优先考虑: '加分项',
  岗位亮点: '岗位亮点',
  职位亮点: '岗位亮点',
  福利待遇: '其他信息',
  其他: '其他信息',
};

const HEADING_RE = /[【\[\(（「『]?(岗位职责|工作职责|职位描述|工作内容|职责描述|核心职责|任职要求|岗位要求|任职资格|任职条件|职位要求|加分项|优先条件|优先考虑|岗位亮点|职位亮点|福利待遇|其他)[】\]\)）」』]?/g;
const NUMBER_RE = /(?:^|\s)(?:\d{1,2}\s*[、.．)）]|[（(]\s*\d{1,2}\s*[)）])/g;

function cleanText(text: string) {
  return text
    .replace(/\r/g, '\n')
    .replace(/\u00a0/g, ' ')
    .replace(/[ \t]+/g, ' ')
    .replace(/\n+/g, ' ')
    .trim();
}

function cleanItem(text: string) {
  return text
    .replace(/^[\s:：;；,，、.。\-【】\[\]「」『』]+/, '')
    .replace(/[\s:：;；,，、.。\-【】\[\]「」『』]+$/, '')
    .trim();
}

function sectionTitleForIntro(text: string) {
  if (/^(工作地点|工作城市|办公地点|base)(?=[:：\s]|$)/i.test(text.trim())) return '基本信息';
  return 'Description';
}

function hasContent(text: string) {
  return /[\p{L}\p{N}]/u.test(text);
}

function splitNumberedItems(text: string) {
  const normalized = cleanItem(cleanText(text));
  if (!normalized) return [];

  const matches = [...normalized.matchAll(NUMBER_RE)];
  if (!matches.length) {
    return normalized
      .split(/(?<=[。；;])\s+/)
      .map(cleanItem)
      .filter((item) => item && hasContent(item));
  }

  const items: string[] = [];
  for (let index = 0; index < matches.length; index += 1) {
    const start = matches[index].index ?? 0;
    const end = matches[index + 1]?.index ?? normalized.length;
    const raw = normalized.slice(start, end);
    const item = cleanItem(raw.replace(/^\s*(?:\d{1,2}\s*[、.．)）]|[（(]\s*\d{1,2}\s*[)）])\s*/, ''));
    if (item && hasContent(item)) items.push(item);
  }

  const prefix = cleanItem(normalized.slice(0, matches[0].index ?? 0));
  return prefix && hasContent(prefix) ? [prefix, ...items] : items;
}

function mergeSection(sections: DescriptionSection[], title: string, body: string) {
  const items = splitNumberedItems(body);
  if (!items.length) return;

  const existing = sections.find((section) => section.title === title);
  if (existing) existing.items.push(...items);
  else sections.push({ title, items });
}

function parseDescription(text: string): DescriptionSection[] {
  const normalized = cleanText(text);
  if (!normalized) return [];

  const matches = [...normalized.matchAll(HEADING_RE)];
  if (!matches.length) {
    return [{ title: 'Description', items: splitNumberedItems(normalized) }];
  }

  const sections: DescriptionSection[] = [];
  const firstHeadingIndex = matches[0].index ?? 0;
  const intro = normalized.slice(0, firstHeadingIndex).trim();
  if (intro) mergeSection(sections, sectionTitleForIntro(intro), intro);

  for (let index = 0; index < matches.length; index += 1) {
    const match = matches[index];
    const rawTitle = match[1] || match[0];
    const start = (match.index ?? 0) + match[0].length;
    const end = matches[index + 1]?.index ?? normalized.length;
    mergeSection(sections, HEADING_LABELS[rawTitle] || rawTitle, normalized.slice(start, end));
  }

  return sections.length ? sections : [{ title: 'Description', items: [normalized] }];
}

function DescriptionContent({ sections }: { sections: DescriptionSection[] }) {
  return (
    <div className="space-y-4">
      {sections.map((section) => (
        <section key={section.title} className="space-y-2">
          <h4 className="text-xs font-semibold uppercase tracking-wide text-zinc-400">{section.title}</h4>
          <ol className="space-y-2">
            {section.items.map((item, index) => (
              <li key={`${section.title}-${index}`} className="flex gap-2 text-sm leading-6 text-zinc-300">
                <span className="mt-0.5 flex h-5 min-w-5 items-center justify-center rounded bg-zinc-800 text-[10px] font-medium text-zinc-500">
                  {index + 1}
                </span>
                <span>{item}</span>
              </li>
            ))}
          </ol>
        </section>
      ))}
    </div>
  );
}

export function JobDescription({ text }: { text?: string }) {
  const { t } = useAppTranslation();
  const sections = useMemo(() => parseDescription(text || ''), [text]);

  if (!text?.trim()) {
    return (
      <div>
        <div className="mb-1 text-xs text-zinc-500">{t('jobs.description')}</div>
        <div className="rounded border border-zinc-800/50 bg-zinc-900/50 p-3 text-sm text-zinc-500">
          {t('jobs.noDescriptionLoaded')}
        </div>
      </div>
    );
  }

  return (
    <div>
      <div className="mb-1.5 text-xs text-zinc-500">{t('jobs.description')}</div>
      <div className="rounded border border-zinc-800/50 bg-zinc-900/50 p-3.5">
        <DescriptionContent sections={sections} />
      </div>
    </div>
  );
}
