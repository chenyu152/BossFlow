import { AlertTriangle, CheckCircle2, Loader2, Send, ShieldCheck, X } from 'lucide-react';
import { useMemo, useState } from 'react';
import type { BatchAutoGreetingRequest, BatchAutoGreetingResponse, Status } from '../types';

export function describeBusyBrowserTask(status?: Status): string {
  const taskNameMap: Partial<Record<Status, string>> = {
    crawling: '岗位采集',
    'career-sync': '招聘官网新岗位巡检',
    'processing-partial': '中断文件恢复',
    'live-status': '岗位状态核验',
    login: 'BOSS 登录鉴权',
    'auto-greeting': '自动打招呼',
    stopping: '任务停止中',
  };
  const label = (status && taskNameMap[status]) || '浏览器后台任务';
  return `当前正在执行「${label}」，无法同时启动另一项浏览器沟通操作（避免抢占同一 Chrome 登录会话触发风控）。请等待当前任务完成，或先点击顶部“终止采集/停止任务”后再发起打招呼。`;
}

export type BatchGreetingCandidate = {
  key: string;
  jobId?: number | null;
  sourceKey?: string;
  title: string;
  company: string;
  communicated: boolean;
  isClosed?: boolean;
  hasCustomDraft: boolean;
  score: number | null;
  hasValidUrl: boolean;
};

export function BatchAutoGreetingDialog({
  project,
  title = '批量自动打招呼（海投）',
  subtitle = '复用同一浏览器会话逐个自动打招呼，实时同步沟通状态，防止重复打扰已沟通过的招聘者。',
  candidates,
  onClose,
  onStart,
}: {
  project: string;
  title?: string;
  subtitle?: string;
  candidates: BatchGreetingCandidate[];
  onClose: () => void;
  onStart: (body: BatchAutoGreetingRequest) => Promise<BatchAutoGreetingResponse | null>;
}) {
  const [sendCustomIfAvailable, setSendCustomIfAvailable] = useState(true);
  const [skipCommunicated, setSkipCommunicated] = useState(true);
  const [minScoreText, setMinScoreText] = useState<'none' | '3.5' | '4.0'>('none');
  const [minDelaySeconds, setMinDelaySeconds] = useState(5);
  const [maxDelaySeconds, setMaxDelaySeconds] = useState(10);
  const [maxBatchSize, setMaxBatchSize] = useState(40);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  const stats = useMemo(() => {
    const minScore = minScoreText === 'none' ? null : Number(minScoreText);
    let communicatedCount = 0;
    let closedCount = 0;
    let scoreFilteredCount = 0;
    let invalidUrlCount = 0;
    const eligible: BatchGreetingCandidate[] = [];

    for (const item of candidates) {
      if (!item.hasValidUrl) {
        invalidUrlCount += 1;
        continue;
      }
      if (item.isClosed) {
        closedCount += 1;
        continue;
      }
      if (skipCommunicated && item.communicated) {
        communicatedCount += 1;
        continue;
      }
      if (minScore !== null && (item.score == null || item.score < minScore)) {
        scoreFilteredCount += 1;
        continue;
      }
      eligible.push(item);
    }

    const capped = eligible.slice(0, Math.max(1, maxBatchSize));
    const customCount = sendCustomIfAvailable ? capped.filter((item) => item.hasCustomDraft).length : 0;
    const defaultCount = capped.length - customCount;

    return {
      total: candidates.length,
      communicatedCount,
      closedCount,
      scoreFilteredCount,
      invalidUrlCount,
      eligibleTotal: eligible.length,
      queuedCount: capped.length,
      customCount,
      defaultCount,
    };
  }, [candidates, maxBatchSize, minScoreText, sendCustomIfAvailable, skipCommunicated]);

  const handleSubmit = async () => {
    if (!stats.queuedCount) return;
    setSubmitting(true);
    setError('');
    try {
      const jobIds = candidates
        .map((c) => c.jobId)
        .filter((id): id is number => typeof id === 'number');
      const sourceKeys = candidates
        .map((c) => c.sourceKey)
        .filter((sk): sk is string => Boolean(sk));
      const minScore = minScoreText === 'none' ? null : Number(minScoreText);
      const lo = Math.max(1, Math.min(minDelaySeconds, maxDelaySeconds));
      const hi = Math.max(lo, maxDelaySeconds);

      const res = await onStart({
        project,
        jobIds,
        sourceKeys,
        sendCustomIfAvailable,
        skipCommunicated,
        minScore,
        minDelaySeconds: lo,
        maxDelaySeconds: hi,
        maxBatchSize: Math.max(1, Math.min(150, maxBatchSize)),
        headless: false,
      });
      if (res) {
        onClose();
      }
    } catch (err) {
      setError((err as Error).message || '启动失败');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center bg-black/70 px-4 py-6"
      onClick={() => { if (!submitting) onClose(); }}
    >
      <div
        className="flex max-h-full w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-zinc-800 bg-zinc-950 shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-zinc-800 px-5 py-4">
          <div>
            <div className="flex items-center gap-2 text-base font-semibold text-zinc-100">
              <Send size={16} className="text-emerald-400" />
              <span>{title}</span>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-zinc-500">{subtitle}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded border border-zinc-800 p-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100"
          >
            <X size={16} />
          </button>
        </div>

        <div className="space-y-4 overflow-y-auto px-5 py-4">
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
            <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 px-3 py-2.5">
              <div className="text-[11px] text-zinc-500">本次选定范围</div>
              <div className="mt-1 text-lg font-semibold text-zinc-100">{stats.total}</div>
            </div>
            <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 px-3 py-2.5">
              <div className="text-[11px] text-zinc-500">已聊过 / 已关闭跳过</div>
              <div className="mt-1 text-lg font-semibold text-amber-300">
                {stats.communicatedCount + stats.closedCount}
                {stats.closedCount > 0 && <span className="ml-1 text-[11px] font-normal text-zinc-400">（含关闭 {stats.closedCount}）</span>}
              </div>
            </div>
            <div className="rounded-lg border border-emerald-800/60 bg-emerald-950/25 px-3 py-2.5">
              <div className="text-[11px] text-emerald-300">预计执行打招呼</div>
              <div className="mt-1 text-lg font-semibold text-emerald-300">{stats.queuedCount}</div>
            </div>
            <div className="rounded-lg border border-zinc-800 bg-zinc-900/50 px-3 py-2.5">
              <div className="text-[11px] text-zinc-500">定制话术 / 默认招呼</div>
              <div className="mt-1 text-sm font-semibold text-zinc-100">
                {stats.customCount} 定制 · {stats.defaultCount} 默认
              </div>
            </div>
          </div>

          <div className="space-y-2.5 rounded-lg border border-zinc-800 bg-zinc-900/40 p-3.5 text-xs">
            <label className="flex cursor-pointer items-start gap-2.5">
              <input
                type="checkbox"
                checked={sendCustomIfAvailable}
                onChange={(e) => setSendCustomIfAvailable(e.target.checked)}
                className="mt-0.5 accent-emerald-500"
              />
              <span>
                <strong className="block text-zinc-200">已有精评话术时自动发送定制对位话术，未精评岗位仅触发 BOSS 默认打招呼</strong>
                <span className="mt-0.5 block leading-relaxed text-zinc-500">
                  未精评岗位只会点击页面“立即沟通”（由 BOSS 直聘自动发出你的平台默认打招呼词，不额外拼凑模板）；已生成精评草稿的岗位会自动填入定制话术并点击发送。
                </span>
              </span>
            </label>

            <label className="flex cursor-pointer items-start gap-2.5 border-t border-zinc-800/70 pt-2.5">
              <input
                type="checkbox"
                checked={skipCommunicated}
                onChange={(e) => setSkipCommunicated(e.target.checked)}
                className="mt-0.5 accent-emerald-500"
              />
              <span>
                <strong className="block text-zinc-200">严格跳过已沟通岗位（三重防重校验）</strong>
                <span className="mt-0.5 block leading-relaxed text-zinc-500">
                  同时校验候选岗位进度、本地打招呼历史、BOSS 求职记录同步库；进入页面后若按钮显示“继续沟通”，也会立即跳过并自动补标为已沟通。
                </span>
              </span>
            </label>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-xs">
            <label className="space-y-1">
              <span className="text-zinc-400">拟人随机间隔（秒）</span>
              <div className="flex items-center gap-1.5">
                <input
                  type="number"
                  min={1}
                  max={120}
                  value={minDelaySeconds}
                  onChange={(e) => setMinDelaySeconds(Number(e.target.value) || 5)}
                  className="w-full rounded border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-zinc-200 outline-none focus:border-emerald-600"
                />
                <span className="text-zinc-500">~</span>
                <input
                  type="number"
                  min={1}
                  max={180}
                  value={maxDelaySeconds}
                  onChange={(e) => setMaxDelaySeconds(Number(e.target.value) || 10)}
                  className="w-full rounded border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-zinc-200 outline-none focus:border-emerald-600"
                />
              </div>
            </label>

            <label className="space-y-1">
              <span className="text-zinc-400">单批最大数量</span>
              <input
                type="number"
                min={1}
                max={150}
                value={maxBatchSize}
                onChange={(e) => setMaxBatchSize(Number(e.target.value) || 40)}
                className="w-full rounded border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-zinc-200 outline-none focus:border-emerald-600"
              />
            </label>

            <label className="space-y-1">
              <span className="text-zinc-400">最低评分过滤</span>
              <select
                value={minScoreText}
                onChange={(e) => setMinScoreText(e.target.value as 'none' | '3.5' | '4.0')}
                className="w-full rounded border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-zinc-200 outline-none focus:border-emerald-600"
              >
                <option value="none">不限评分（海投全部）</option>
                <option value="3.5">仅 ≥ 3.5（可以看看及以上）</option>
                <option value="4.0">仅 ≥ 4.0（优先查看高匹配）</option>
              </select>
            </label>
          </div>

          {stats.eligibleTotal > stats.queuedCount && (
            <div className="flex items-center gap-2 rounded border border-zinc-800 bg-zinc-900/50 px-3 py-2 text-xs text-zinc-400">
              <CheckCircle2 size={14} className="shrink-0 text-emerald-400" />
              <span>
                符合条件的未沟通岗位共 {stats.eligibleTotal} 个，受单批上限保护本次先执行前 {stats.queuedCount} 个。
              </span>
            </div>
          )}

          <div className="flex items-start gap-2 rounded-lg border border-amber-800/50 bg-amber-950/25 p-3 text-xs leading-relaxed text-amber-300">
            <ShieldCheck size={15} className="mt-0.5 shrink-0" />
            <span>
              安全护栏：执行期间可随时点击顶部“终止”随时停止；若遇到 BOSS 滑块验证、登录失效或当日开聊次数达上限，任务会立即自动熔断暂停并保留可见浏览器窗口供你查看。
            </span>
          </div>

          {error && (
            <div className="flex items-start gap-2 rounded border border-red-800/60 bg-red-950/30 px-3 py-2 text-xs text-red-300">
              <AlertTriangle size={14} className="mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2.5 border-t border-zinc-800 px-5 py-3.5">
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded border border-zinc-800 px-3.5 py-1.5 text-xs font-medium text-zinc-300 hover:bg-zinc-900"
          >
            取消
          </button>
          <button
            type="button"
            onClick={() => { void handleSubmit(); }}
            disabled={submitting || stats.queuedCount === 0}
            className="inline-flex items-center gap-1.5 rounded bg-emerald-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-45 transition-colors"
          >
            {submitting ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />}
            <span>开始自动打招呼（{stats.queuedCount} 个）</span>
          </button>
        </div>
      </div>
    </div>
  );
}
