import {
  BookOpenText,
  Edit3,
  ExternalLink,
  FolderGit2,
  FolderOpen,
  Hash,
  Link2,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  Search,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { bossApi } from '../api';
import type {
  InterviewStory,
  InterviewStoryBankResponse,
  InterviewStoryDraft,
  InterviewStoryDraftPromoteResponse,
  InterviewStoryDraftsResponse,
  MemoryNote,
  MemoryNoteKind,
  MemoryNotesResponse,
} from '../types';

const STORY_DRAFT_TRANSFER_KEY = 'bossspider:story-draft-transfer';

const KIND_LABELS: Record<MemoryNoteKind, string> = {
  project_story: '项目 / 经历案例',
  interview_debrief: '面后 1 分钟复盘',
  capability_proof: '能力核验佐证',
  free_note: '自由随手记',
};

const KIND_SHORT_LABELS: Record<MemoryNoteKind, string> = {
  project_story: '经历案例',
  interview_debrief: '面后复盘',
  capability_proof: '能力佐证',
  free_note: '随手记',
};

const KIND_BADGE_CLASSES: Record<MemoryNoteKind, string> = {
  project_story: 'border-indigo-800/60 bg-indigo-950/30 text-indigo-300',
  interview_debrief: 'border-amber-800/60 bg-amber-950/30 text-amber-300',
  capability_proof: 'border-emerald-800/60 bg-emerald-950/30 text-emerald-300',
  free_note: 'border-zinc-700 bg-zinc-900 text-zinc-300',
};

function buildMarkdownFromIncomingStory(story: InterviewStory): { title: string; body: string; tags: string[] } {
  const sections: string[] = [];
  if (story.rawNote?.trim()) sections.push(story.rawNote.trim());
  if (story.situation?.trim()) sections.push(`### 场景 (S)\n${story.situation.trim()}`);
  if (story.task?.trim()) sections.push(`### 任务 (T)\n${story.task.trim()}`);
  if (story.action?.trim()) sections.push(`### 行动 (A)\n${story.action.trim()}`);
  if (story.result?.trim()) sections.push(`### 结果 (R)\n${story.result.trim()}`);
  if (story.reflection?.trim()) sections.push(`### 复盘反思\n${story.reflection.trim()}`);
  return {
    title: story.title?.trim() || '',
    body: sections.join('\n\n'),
    tags: story.tags || [],
  };
}

export function Story({
  project = '',
  incomingDraft,
  onIncomingDraftConsumed,
}: {
  project?: string;
  onLoadStoryBank?: () => Promise<InterviewStoryBankResponse | null>;
  onSaveStoryBank?: (stories: InterviewStory[]) => Promise<InterviewStoryBankResponse | null>;
  onLoadStoryDrafts?: () => Promise<InterviewStoryDraftsResponse | null>;
  onSaveStoryDrafts?: (drafts: InterviewStoryDraft[]) => Promise<InterviewStoryDraftsResponse | null>;
  onPromoteStoryDraft?: (draftId: string, draft: InterviewStoryDraft) => Promise<InterviewStoryDraftPromoteResponse | null>;
  incomingDraft?: InterviewStory | null;
  selectedDraftId?: string;
  targetRequestId?: number;
  onIncomingDraftConsumed?: () => void;
}) {
  const [memoryData, setMemoryData] = useState<MemoryNotesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [kindFilter, setKindFilter] = useState<'all' | MemoryNoteKind>('all');

  // Quick Capture composer state
  const [composerOpen, setComposerOpen] = useState(false);
  const [quickKind, setQuickKind] = useState<MemoryNoteKind>('project_story');
  const [quickTitle, setQuickTitle] = useState('');
  const [quickCompany, setQuickCompany] = useState('');
  const [quickBody, setQuickBody] = useState('');
  const [quickTags, setQuickTags] = useState('');
  const [quickAutoExtract, setQuickAutoExtract] = useState(true);
  const [creating, setCreating] = useState(false);

  // Inline Markdown editing state
  const [editing, setEditing] = useState(false);
  const [editTitle, setEditTitle] = useState('');
  const [editBody, setEditBody] = useState('');
  const [editTags, setEditTags] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);

  // AI Indexing state
  const [extractingId, setExtractingId] = useState('');

  // Obsidian Vault settings modal
  const [vaultModalOpen, setVaultModalOpen] = useState(false);
  const [vaultInput, setVaultInput] = useState('');
  const [savingVault, setSavingVault] = useState(false);

  const loadMemories = useCallback(async (preferredId?: string) => {
    setLoading(true);
    setError('');
    try {
      const data = await bossApi.getMemoryNotes(project);
      setMemoryData(data);
      setVaultInput(data.vaultDir || '');
      if (preferredId && data.notes.some((n) => n.id === preferredId)) {
        setSelectedId(preferredId);
      } else if (data.notes.length > 0) {
        setSelectedId((prev) => (prev && data.notes.some((n) => n.id === prev) ? prev : data.notes[0].id));
      } else {
        setSelectedId('');
      }
    } catch (err) {
      setError((err as Error).message || '加载案例记忆库失败');
    } finally {
      setLoading(false);
    }
  }, [project]);

  useEffect(() => {
    void loadMemories();
  }, [loadMemories]);

  // Consume incoming story draft from Interview / MockInterview seamlessly into Quick Capture
  useEffect(() => {
    let incoming: InterviewStory | null = incomingDraft || null;
    if (!incoming) {
      const cached = window.sessionStorage.getItem(STORY_DRAFT_TRANSFER_KEY);
      if (cached) {
        window.sessionStorage.removeItem(STORY_DRAFT_TRANSFER_KEY);
        try {
          incoming = JSON.parse(cached) as InterviewStory;
        } catch {
          incoming = null;
        }
      }
    } else {
      window.sessionStorage.removeItem(STORY_DRAFT_TRANSFER_KEY);
      onIncomingDraftConsumed?.();
    }
    if (incoming) {
      const converted = buildMarkdownFromIncomingStory(incoming);
      setQuickKind('project_story');
      setQuickTitle(converted.title);
      setQuickBody(converted.body);
      setQuickTags(converted.tags.join(', '));
      setComposerOpen(true);
    }
  }, [incomingDraft, onIncomingDraftConsumed]);

  const notes = memoryData?.notes || [];
  const filteredNotes = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return notes.filter((note) => {
      if (kindFilter !== 'all' && note.kind !== kindFilter) return false;
      if (!q) return true;
      const haystack = [
        note.title,
        note.body,
        note.company,
        note.role,
        note.aiSummary,
        ...note.tags,
        ...note.capabilities,
      ].join(' ').toLowerCase();
      return haystack.includes(q);
    });
  }, [kindFilter, notes, searchQuery]);

  const selectedNote: MemoryNote | null = useMemo(
    () => notes.find((n) => n.id === selectedId) || filteredNotes[0] || null,
    [filteredNotes, notes, selectedId],
  );

  useEffect(() => {
    setEditing(false);
    if (selectedNote) {
      setEditTitle(selectedNote.title);
      setEditBody(selectedNote.body);
      setEditTags(selectedNote.tags.join(', '));
    }
  }, [selectedNote?.id]);

  const handleQuickCreate = async () => {
    if (!quickBody.trim() && !quickTitle.trim()) return;
    setCreating(true);
    setError('');
    try {
      const tags = quickTags.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      const res = await bossApi.createMemoryNote({
        project,
        title: quickTitle.trim(),
        body: quickBody.trim(),
        kind: quickKind,
        company: quickCompany.trim(),
        tags,
        autoExtract: quickAutoExtract,
      });
      setMemoryData(res.memory);
      if (res.note) setSelectedId(res.note.id);
      setQuickTitle('');
      setQuickCompany('');
      setQuickBody('');
      setQuickTags('');
      setComposerOpen(false);
      setNotice(quickAutoExtract ? '已沉淀为 Markdown 笔记并完成 AI 能力索引提炼' : '已沉淀为本地 Markdown 笔记');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setCreating(false);
    }
  };

  const handleSaveInlineEdit = async () => {
    if (!selectedNote) return;
    setSavingEdit(true);
    setError('');
    try {
      const tags = editTags.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
      const res = await bossApi.updateMemoryNote(selectedNote.id, {
        project,
        title: editTitle.trim(),
        body: editBody,
        tags,
      });
      setMemoryData(res.memory);
      setEditing(false);
      setNotice('已同步保存至本地 Markdown 文件');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSavingEdit(false);
    }
  };

  const handleExtractAiIndex = async (note: MemoryNote) => {
    setExtractingId(note.id);
    setError('');
    try {
      const res = await bossApi.extractMemoryIndex(note.id, project);
      setMemoryData(res.memory);
      setNotice('已提炼能力标签与 STAR 摘要写入 YAML Frontmatter（原笔记正文未改动）');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setExtractingId('');
    }
  };

  const handleDeleteNote = async (note: MemoryNote) => {
    if (!window.confirm(`确定删除笔记「${note.title}」（${note.fileName}）吗？`)) return;
    setError('');
    try {
      const res = await bossApi.deleteMemoryNote(note.id, project);
      setMemoryData(res.memory);
      setNotice('已删除笔记');
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const handleSaveVaultDir = async () => {
    setSavingVault(true);
    setError('');
    try {
      const res = await bossApi.saveMemorySettings(vaultInput.trim(), project);
      setMemoryData(res);
      if (res.notes.length > 0) setSelectedId(res.notes[0].id);
      setVaultModalOpen(false);
      setNotice(res.usingCustomDir ? `已连接目录：${res.activeDir}` : '已恢复使用默认本地记忆目录');
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSavingVault(false);
    }
  };

  const openInObsidian = (note: MemoryNote) => {
    window.open(note.obsidianUri, '_blank');
  };

  return (
    <div className="story-page flex h-full min-h-0 flex-col gap-3.5">
      {/* Header Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h2 className="text-lg font-semibold text-zinc-100">案例与长期记忆库</h2>
            <button
              type="button"
              onClick={() => setVaultModalOpen(true)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                memoryData?.isObsidianVault
                  ? 'border-purple-700/70 bg-purple-950/35 text-purple-200 hover:bg-purple-950/55'
                  : 'border-zinc-700 bg-zinc-900 text-zinc-300 hover:border-indigo-600'
              }`}
              title={memoryData?.activeDir || ''}
            >
              <FolderGit2 size={12} />
              {memoryData?.isObsidianVault
                ? `Obsidian Vault: ${memoryData.obsidianVaultName}`
                : memoryData?.usingCustomDir
                  ? '自定义 Markdown 目录已连接'
                  : '绑定 Obsidian 目录'}
            </button>
          </div>
          <p className="mt-1 text-xs text-zinc-500">
            纯 Markdown + Frontmatter 单文件存储，平时在 Obsidian 随手记复盘或在此速记，AI 仅在元数据层提炼标签供面试准备与 Agent 长期调用（共 {notes.length} 篇）
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void loadMemories(selectedId)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded border border-zinc-800 px-3 py-1.5 text-xs font-medium text-zinc-300 hover:bg-zinc-900 disabled:opacity-50"
            title="重新扫描本地文件夹中的 .md 笔记"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            扫描同步
          </button>
          <button
            type="button"
            onClick={() => setVaultModalOpen(true)}
            className="inline-flex items-center gap-1.5 rounded border border-zinc-800 px-3 py-1.5 text-xs font-medium text-zinc-300 hover:bg-zinc-900"
          >
            <FolderOpen size={13} />
            配置目录
          </button>
          <button
            type="button"
            onClick={() => setComposerOpen((v) => !v)}
            className="inline-flex items-center gap-1.5 rounded bg-indigo-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
          >
            <Plus size={14} />
            随手记 / 面后复盘
          </button>
        </div>
      </div>

      {(error || notice) && (
        <div
          className={`flex items-center justify-between rounded border px-3 py-2 text-xs ${
            error
              ? 'border-red-900/60 bg-red-950/25 text-red-300'
              : 'border-emerald-900/60 bg-emerald-950/25 text-emerald-300'
          }`}
        >
          <span>{error || notice}</span>
          <button
            type="button"
            onClick={() => {
              setError('');
              setNotice('');
            }}
            className="text-zinc-400 hover:text-zinc-200"
          >
            <X size={13} />
          </button>
        </div>
      )}

      {/* Effortless 1-Box Quick Capture Composer */}
      {composerOpen && (
        <div className="rounded-lg border border-indigo-800/60 bg-zinc-950 p-4 shadow-lg">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <div className="flex items-center gap-1.5">
              {(['project_story', 'interview_debrief', 'free_note'] as MemoryNoteKind[]).map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => setQuickKind(k)}
                  className={`rounded px-2.5 py-1 text-xs font-medium border transition-colors ${
                    quickKind === k
                      ? 'border-indigo-600 bg-indigo-950/50 text-indigo-200'
                      : 'border-zinc-800 text-zinc-400 hover:bg-zinc-900'
                  }`}
                >
                  {KIND_LABELS[k]}
                </button>
              ))}
            </div>
            <button type="button" onClick={() => setComposerOpen(false)} className="text-zinc-500 hover:text-zinc-300">
              <X size={15} />
            </button>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3 mb-2.5">
            <input
              value={quickTitle}
              onChange={(e) => setQuickTitle(e.target.value)}
              placeholder="可选标题（留空将自动从首句/AI提炼生成）"
              className="rounded border border-zinc-800 bg-zinc-900/60 px-3 py-1.5 text-xs text-zinc-200 outline-none focus:border-indigo-600 sm:col-span-2"
            />
            <input
              value={quickKind === 'interview_debrief' ? quickCompany : quickTags}
              onChange={(e) => (quickKind === 'interview_debrief' ? setQuickCompany(e.target.value) : setQuickTags(e.target.value))}
              placeholder={quickKind === 'interview_debrief' ? '面试公司/岗位（如：字节 AI PM）' : '可选标签（逗号分隔）'}
              className="rounded border border-zinc-800 bg-zinc-900/60 px-3 py-1.5 text-xs text-zinc-200 outline-none focus:border-indigo-600"
            />
          </div>

          <textarea
            value={quickBody}
            onChange={(e) => setQuickBody(e.target.value)}
            onKeyDown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                e.preventDefault();
                void handleQuickCreate();
              }
            }}
            rows={4}
            placeholder={
              quickKind === 'interview_debrief'
                ? '面完趁热随手记几句：被问了哪些深水区真题？哪个点答得好、哪个点卡壳了？（支持 Markdown 与 [[Obsidian双链]]，按 Ctrl+Enter 直接沉淀）'
                : '不用拆 STAR 表格！直接用大白话写下你做过的项目难点、做出的关键决策或量化结果（支持 Markdown 与 [[Obsidian双链]]，按 Ctrl+Enter 直接沉淀）'
            }
            className="w-full rounded border border-zinc-800 bg-zinc-900/50 p-3 text-sm leading-6 text-zinc-200 outline-none focus:border-indigo-600 resize-y"
          />

          <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-zinc-400">
              <input
                type="checkbox"
                checked={quickAutoExtract}
                onChange={(e) => setQuickAutoExtract(e.target.checked)}
                className="accent-indigo-500"
              />
              <Sparkles size={13} className="text-indigo-400" />
              <span>保存后由抽取模型（支持本地小模型）自动在 Frontmatter 提炼能力标签与 STAR 索引（不改动正文）</span>
            </label>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => setComposerOpen(false)}
                className="rounded border border-zinc-800 px-3 py-1.5 text-xs text-zinc-400 hover:bg-zinc-900"
              >
                取消
              </button>
              <button
                type="button"
                onClick={() => void handleQuickCreate()}
                disabled={creating || (!quickBody.trim() && !quickTitle.trim())}
                className="inline-flex items-center gap-1.5 rounded bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {creating ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}
                {creating ? '正在写入 .md…' : '沉淀为 Markdown'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Main Split Workspace: Card Stream + Markdown Reader & AI Frontmatter Index */}
      <div className="flex min-h-0 flex-1 overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950/50">
        {/* Left Sidebar: Memory Cards */}
        <aside className="flex w-80 shrink-0 flex-col border-r border-zinc-800 bg-zinc-950/80 lg:w-96">
          <div className="space-y-2.5 border-b border-zinc-800 p-3">
            <div className="relative">
              <Search size={13} className="absolute left-2.5 top-2.5 text-zinc-500" />
              <input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="搜索记忆标题、全文、能力标签…"
                className="w-full rounded border border-zinc-800 bg-zinc-900/70 py-1.5 pl-8 pr-3 text-xs text-zinc-200 outline-none focus:border-indigo-600"
              />
            </div>
            <div className="flex flex-wrap gap-1">
              {(
                [
                  ['all', '全部'],
                  ['project_story', '经历案例'],
                  ['interview_debrief', '面后复盘'],
                  ['capability_proof', '能力佐证'],
                ] as const
              ).map(([val, label]) => (
                <button
                  key={val}
                  type="button"
                  onClick={() => setKindFilter(val)}
                  className={`rounded px-2 py-0.5 text-[11px] font-medium transition-colors ${
                    kindFilter === val
                      ? 'bg-indigo-600 text-white'
                      : 'bg-zinc-900 text-zinc-400 hover:text-zinc-200'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="flex-1 overflow-y-auto divide-y divide-zinc-800/60">
            {loading && !notes.length ? (
              <div className="flex items-center justify-center gap-2 py-12 text-xs text-zinc-500">
                <Loader2 size={14} className="animate-spin" />
                正在扫描本地 Markdown 记忆库…
              </div>
            ) : filteredNotes.length === 0 ? (
              <div className="p-6 text-center text-xs leading-relaxed text-zinc-500">
                <BookOpenText size={24} className="mx-auto mb-2 text-zinc-700" />
                {notes.length === 0
                  ? '记忆库还是空的。点击右上角「随手记 / 面后复盘」，或者直接绑定你的 Obsidian 复盘文件夹即可自动加载！'
                  : '没有匹配的记忆笔记'}
              </div>
            ) : (
              filteredNotes.map((note) => {
                const active = selectedNote?.id === note.id;
                const fallbackSnippet = note.aiSummary
                  || note.preview
                  || (note.tags.length ? `关联标签：${note.tags.map((t) => `#${t}`).join(' ')}` : '点击补充笔记正文…');
                return (
                  <button
                    key={note.id}
                    type="button"
                    onClick={() => setSelectedId(note.id)}
                    className={`memory-card ${active ? 'memory-card--active' : ''}`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="memory-card__title line-clamp-1">{note.title}</span>
                      <span className={`shrink-0 rounded border px-1.5 py-0.5 text-[10px] font-medium ${KIND_BADGE_CLASSES[note.kind]}`}>
                        {KIND_SHORT_LABELS[note.kind]}
                      </span>
                    </div>
                    <p className="memory-card__preview mt-1 line-clamp-2">
                      {fallbackSnippet}
                    </p>
                    <div className="mt-2 flex flex-wrap items-center justify-between gap-1.5">
                      <div className="flex flex-wrap gap-1 min-w-0">
                        {note.capabilities.slice(0, 2).map((cap) => (
                          <span key={cap} className="memory-cap-chip !px-1.5 !py-0.5 !text-[10px]">
                            {cap}
                          </span>
                        ))}
                        {note.tags.slice(0, 2).map((tag) => (
                          <span key={tag} className="memory-tag-chip !px-1.5 !py-0.5 !text-[10px]">
                            #{tag}
                          </span>
                        ))}
                      </div>
                      <span className="memory-card__date shrink-0">{note.updatedAt.slice(5, 16)}</span>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </aside>

        {/* Right Detail Pane */}
        <section className="flex min-w-0 flex-1 flex-col bg-zinc-950/30">
          {!selectedNote ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <BookOpenText size={32} className="text-zinc-700" />
              <div className="mt-3 text-sm font-medium text-zinc-300">选择或新建一篇职业记忆笔记</div>
              <p className="mt-1 max-w-md text-xs leading-relaxed text-zinc-500">
                每一篇记忆都是本地目录中的标准 `.md` 文件。你可以绑定 Obsidian Vault 用你最顺手的双链与日常工作流随时积累，BossFlow 会自动读取并为面试准备与 Agent 建立能力索引。
              </p>
            </div>
          ) : (
            <>
              {/* Detail Header */}
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-800 px-6 py-4">
                <div className="min-w-0 flex-1">
                  {editing ? (
                    <input
                      value={editTitle}
                      onChange={(e) => setEditTitle(e.target.value)}
                      className="w-full rounded border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-base font-semibold text-zinc-100 outline-none focus:border-indigo-500"
                    />
                  ) : (
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-base font-semibold text-zinc-100">{selectedNote.title}</h3>
                      <span className={`rounded border px-2 py-0.5 text-[11px] ${KIND_BADGE_CLASSES[selectedNote.kind]}`}>
                        {KIND_LABELS[selectedNote.kind]}
                      </span>
                      {selectedNote.company && (
                        <span className="rounded bg-zinc-900 px-2 py-0.5 text-[11px] text-zinc-300">
                          {selectedNote.company} {selectedNote.role ? `· ${selectedNote.role}` : ''}
                        </span>
                      )}
                    </div>
                  )}
                  <div className="mt-1.5 flex flex-wrap items-center gap-3 text-[11px] text-zinc-500">
                    <span className="truncate max-w-lg" title={selectedNote.filePath}>{selectedNote.fileName}</span>
                    <span>更新于 {selectedNote.updatedAt}</span>
                  </div>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => openInObsidian(selectedNote)}
                    className="memory-obsidian-btn"
                    title="通过 obsidian:// 协议直接在 Obsidian 客户端中打开此 Markdown 文件"
                  >
                    <ExternalLink size={13} />
                    在 Obsidian 中打开
                  </button>

                  <button
                    type="button"
                    onClick={() => void handleExtractAiIndex(selectedNote)}
                    disabled={extractingId === selectedNote.id}
                    className="inline-flex items-center gap-1.5 rounded border border-indigo-700/70 bg-indigo-950/30 px-3 py-1.5 text-xs font-medium text-indigo-200 hover:bg-indigo-950/55 disabled:opacity-50 transition-colors"
                    title="调用抽取模型（如本地小模型）提炼 STAR 要素与能力标签到 Frontmatter，绝不修改正文"
                  >
                    {extractingId === selectedNote.id ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />}
                    {selectedNote.hasAiIndex ? '更新 AI 索引' : 'AI 提炼索引'}
                  </button>

                  {!editing ? (
                    <button
                      type="button"
                      onClick={() => setEditing(true)}
                      className="inline-flex items-center gap-1.5 rounded border border-zinc-800 px-2.5 py-1.5 text-xs text-zinc-300 hover:bg-zinc-900"
                    >
                      <Edit3 size={13} />
                      编辑
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void handleSaveInlineEdit()}
                      disabled={savingEdit}
                      className="inline-flex items-center gap-1.5 rounded bg-indigo-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                    >
                      {savingEdit ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}
                      保存
                    </button>
                  )}

                  <button
                    type="button"
                    onClick={() => void handleDeleteNote(selectedNote)}
                    className="rounded border border-zinc-800 p-1.5 text-zinc-400 hover:border-red-900 hover:bg-red-950/30 hover:text-red-300"
                    title="删除此 Markdown 笔记"
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </div>

              {/* Detail Body + Side/Top AI Index */}
              <div className="flex-1 overflow-y-auto p-6 space-y-5">
                {/* Non-Destructive AI Index Card (Frontmatter View) */}
                {(selectedNote.hasAiIndex || selectedNote.tags.length > 0 || selectedNote.wikilinks.length > 0) && !editing && (
                  <div className="rounded-lg border border-zinc-800 bg-zinc-900/35 p-4 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-indigo-300">
                        <Sparkles size={13} />
                        <span>Agent 结构化记忆索引（存储于 YAML Frontmatter，不侵入正文）</span>
                      </div>
                    </div>

                    {selectedNote.aiSummary && (
                      <p className="text-xs leading-relaxed text-zinc-200 bg-zinc-950/60 rounded border border-zinc-800/80 px-3 py-2">
                        {selectedNote.aiSummary}
                      </p>
                    )}

                    {(selectedNote.star.situation || selectedNote.star.task || selectedNote.star.action || selectedNote.star.result) && (
                      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
                        {selectedNote.star.situation && (
                          <div className="rounded border border-zinc-800/80 bg-zinc-950/50 p-2.5">
                            <span className="font-semibold text-zinc-400">S 场景 / 背景：</span>
                            <span className="text-zinc-300">{selectedNote.star.situation}</span>
                          </div>
                        )}
                        {selectedNote.star.task && (
                          <div className="rounded border border-zinc-800/80 bg-zinc-950/50 p-2.5">
                            <span className="font-semibold text-zinc-400">T 目标 / 挑战：</span>
                            <span className="text-zinc-300">{selectedNote.star.task}</span>
                          </div>
                        )}
                        {selectedNote.star.action && (
                          <div className="rounded border border-zinc-800/80 bg-zinc-950/50 p-2.5">
                            <span className="font-semibold text-zinc-400">A 核心行动：</span>
                            <span className="text-zinc-300">{selectedNote.star.action}</span>
                          </div>
                        )}
                        {selectedNote.star.result && (
                          <div className="rounded border border-zinc-800/80 bg-zinc-950/50 p-2.5">
                            <span className="font-semibold text-emerald-400">R 量化结果：</span>
                            <span className="text-zinc-200">{selectedNote.star.result}</span>
                          </div>
                        )}
                      </div>
                    )}

                    <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                      {selectedNote.capabilities.map((cap) => (
                        <span key={cap} className="memory-cap-chip">
                          {cap}
                        </span>
                      ))}
                      {selectedNote.tags.map((tag) => (
                        <span key={tag} className="memory-tag-chip">
                          <Hash size={10} />
                          {tag}
                        </span>
                      ))}
                      {selectedNote.wikilinks.map((wl) => (
                        <span key={wl} className="memory-wikilink-chip">
                          <Link2 size={10} />
                          [[{wl}]]
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {/* Freeform Markdown Body */}
                {editing ? (
                  <div className="space-y-3">
                    <label className="block space-y-1">
                      <span className="text-xs text-zinc-400">标签（逗号分隔，写入 YAML Frontmatter）</span>
                      <input
                        value={editTags}
                        onChange={(e) => setEditTags(e.target.value)}
                        className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-200 outline-none focus:border-indigo-600"
                      />
                    </label>
                    <label className="block space-y-1">
                      <span className="text-xs text-zinc-400">Markdown 正文（支持任意自由格式与 Obsidian 双链）</span>
                      <textarea
                        value={editBody}
                        onChange={(e) => setEditBody(e.target.value)}
                        rows={18}
                        className="w-full rounded border border-zinc-800 bg-zinc-900/80 p-4 font-mono text-sm leading-6 text-zinc-200 outline-none focus:border-indigo-600 resize-y"
                      />
                    </label>
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => {
                          setEditing(false);
                          setEditTitle(selectedNote.title);
                          setEditBody(selectedNote.body);
                          setEditTags(selectedNote.tags.join(', '));
                        }}
                        className="rounded border border-zinc-800 px-3 py-1.5 text-xs text-zinc-400 hover:bg-zinc-900"
                      >
                        取消修改
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleSaveInlineEdit()}
                        disabled={savingEdit}
                        className="inline-flex items-center gap-1.5 rounded bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                      >
                        <Save size={13} />
                        保存 Markdown
                      </button>
                    </div>
                  </div>
                ) : selectedNote.body && selectedNote.body.trim() ? (
                  <article className="markdown-preview max-w-none rounded-lg border border-zinc-800/70 bg-zinc-950/40 px-7 py-6 text-sm leading-7">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>
                      {selectedNote.body}
                    </ReactMarkdown>
                  </article>
                ) : (
                  <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-zinc-800 bg-zinc-950/30 px-7 py-10 text-center">
                    <p className="text-xs text-zinc-500">这篇笔记目前只有标题或标签，尚未填写详细正文。</p>
                    <div className="flex items-center gap-2 mt-1">
                      <button
                        type="button"
                        onClick={() => setEditing(true)}
                        className="inline-flex items-center gap-1.5 rounded border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
                      >
                        <Edit3 size={12} />
                        在此补充 Markdown 正文
                      </button>
                      <button
                        type="button"
                        onClick={() => openInObsidian(selectedNote)}
                        className="memory-obsidian-btn !py-1.5"
                      >
                        <ExternalLink size={12} />
                        在 Obsidian 中编写
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </>
          )}
        </section>
      </div>

      {/* Bind Obsidian Vault Folder Modal */}
      {vaultModalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4" onClick={() => setVaultModalOpen(false)}>
          <div
            className="w-full max-w-lg rounded-lg border border-zinc-800 bg-zinc-950 p-6 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-base font-semibold text-zinc-100">绑定 Obsidian Vault 记忆目录</h3>
              <button type="button" onClick={() => setVaultModalOpen(false)} className="text-zinc-400 hover:text-zinc-200">
                <X size={16} />
              </button>
            </div>
            <p className="text-xs leading-relaxed text-zinc-400 mb-4">
              填入你本地 Obsidian 仓库下的某个子文件夹绝对路径（例如 <code className="text-indigo-300">D:\Obsidian\MyVault\求职复盘</code>）。
              绑定后：
              <br />• 你在 Obsidian 里平时写的项目复盘、面经笔记（<code>.md</code>）会自动同步进来；
              <br />• BossFlow 中的随手记与能力佐证也会直接写成该目录下的标准 Markdown 文件；
              <br />• 留空保存则使用 BossFlow 默认跨目标记忆目录（<code>{memoryData?.defaultDir}</code>）。
            </p>
            <label className="block space-y-1.5 mb-5">
              <span className="text-xs font-medium text-zinc-300">Obsidian 文件夹路径</span>
              <input
                value={vaultInput}
                onChange={(e) => setVaultInput(e.target.value)}
                placeholder="例如：D:\Obsidian\MyVault\Career\Stories"
                className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600"
              />
            </label>
            <div className="flex items-center justify-between">
              <button
                type="button"
                onClick={() => setVaultInput('')}
                className="text-xs text-zinc-500 hover:text-zinc-300"
              >
                恢复默认目录
              </button>
              <div className="flex gap-2">
                <button
                  type="button"
                  onClick={() => setVaultModalOpen(false)}
                  className="rounded border border-zinc-800 px-4 py-1.5 text-xs text-zinc-300 hover:bg-zinc-900"
                >
                  取消
                </button>
                <button
                  type="button"
                  onClick={() => void handleSaveVaultDir()}
                  disabled={savingVault}
                  className="inline-flex items-center gap-1.5 rounded bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {savingVault ? <Loader2 size={13} className="animate-spin" /> : <Save size={13} />}
                  保存并同步
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
