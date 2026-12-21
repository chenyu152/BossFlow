import { AlertCircle, CheckCircle2, ExternalLink, Loader2, RefreshCw, Sparkles, X } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { bossApi } from '../api';
import type { OfficialApplyAiFillResponse, OfficialApplyInspectionResponse } from '../types';

export type OfficialApplyTarget = {
  project: string;
  jobId?: number | null;
  sourceKey?: string;
  title: string;
  company: string;
  url: string;
};

export function OfficialApplyModal({
  target,
  onClose,
  onMarkSubmitted,
  onShowNotice,
}: {
  target: OfficialApplyTarget;
  onClose: () => void;
  onMarkSubmitted?: () => Promise<void> | void;
  onShowNotice?: (message: string) => void;
}) {
  const [inspection, setInspection] = useState<OfficialApplyInspectionResponse | null>(null);
  const [fillResult, setFillResult] = useState<OfficialApplyAiFillResponse | null>(null);
  const [opening, setOpening] = useState(true);
  const [filling, setFilling] = useState(false);
  const [marking, setMarking] = useState(false);
  const [error, setError] = useState('');
  const initialOpenedRef = useRef(false);

  const runOpenOrRecheck = useCallback(async (recheckOnly: boolean) => {
    setOpening(true);
    setError('');
    if (!recheckOnly) setFillResult(null);
    try {
      const res = await bossApi.openOfficialApply({
        project: target.project,
        jobId: target.jobId ?? undefined,
        sourceKey: target.sourceKey || '',
        url: target.url,
        recheckOnly,
      });
      setInspection(res);
    } catch (err) {
      setError((err as Error).message || '打开官网投递页面失败');
    } finally {
      setOpening(false);
    }
  }, [target]);

  useEffect(() => {
    if (initialOpenedRef.current) return;
    initialOpenedRef.current = true;
    void runOpenOrRecheck(false);
  }, [runOpenOrRecheck]);

  const handleAiFill = async () => {
    setFilling(true);
    setError('');
    try {
      const res = await bossApi.aiFillOfficialApply({
        project: target.project,
        jobId: target.jobId ?? undefined,
        sourceKey: target.sourceKey || '',
      });
      setFillResult(res);
      onShowNotice?.(res.message);
    } catch (err) {
      setError((err as Error).message || 'AI 辅助填写失败');
    } finally {
      setFilling(false);
    }
  };

  const handleMarkSubmitted = async () => {
    if (!onMarkSubmitted) {
      onClose();
      return;
    }
    setMarking(true);
    try {
      await onMarkSubmitted();
      onShowNotice?.(`已将「${target.company} · ${target.title}」标记为已投递简历`);
      onClose();
    } catch (err) {
      setError((err as Error).message || '更新投递状态失败');
    } finally {
      setMarking(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-[70] flex items-center justify-center bg-black/70 px-4 py-6"
      onClick={onClose}
    >
      <div
        className="flex max-h-full w-full max-w-xl flex-col overflow-hidden rounded-xl border border-zinc-800 bg-zinc-950 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-zinc-800 px-5 py-4">
          <div className="min-w-0">
            <div className="text-base font-semibold text-zinc-100">
              官网投递简历 · {target.company}
            </div>
            <div className="mt-0.5 truncate text-xs text-zinc-400" title={target.title}>
              {target.title}
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-zinc-800 p-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
          >
            <X size={16} />
          </button>
        </div>

        <div className="space-y-4 overflow-y-auto px-5 py-4 text-xs">
          {opening ? (
            <div className="flex items-center gap-2.5 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 text-zinc-300">
              <Loader2 size={16} className="animate-spin text-sky-400 shrink-0" />
              <span>正在浏览器中打开官网页面并检查登录及简历表单状态…</span>
            </div>
          ) : inspection ? (
            <>
              {inspection.state === 'login_required' && (
                <div className="flex items-start gap-2.5 rounded-lg border border-amber-800/60 bg-amber-950/30 p-3.5 leading-relaxed text-amber-200">
                  <AlertCircle size={16} className="mt-0.5 shrink-0 text-amber-400" />
                  <div>
                    <div className="font-medium text-amber-100">请先在浏览器中登录官网账号</div>
                    <p className="mt-1 text-amber-200/90">{inspection.message}</p>
                  </div>
                </div>
              )}

              {inspection.state === 'has_empty_fields' && (
                <div className="space-y-3 rounded-lg border border-sky-800/60 bg-sky-950/25 p-3.5 leading-relaxed text-zinc-200">
                  <div className="flex items-start gap-2">
                    <Sparkles size={16} className="mt-0.5 shrink-0 text-sky-400" />
                    <div>
                      <div className="font-medium text-sky-200">
                        检测到 {inspection.emptyFieldCount} 项未填写内容，是否需要 AI 辅助填写？
                      </div>
                      <p className="mt-1 text-zinc-300">{inspection.message}</p>
                    </div>
                  </div>
                  {inspection.emptyFieldLabels.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {inspection.emptyFieldLabels.map((lbl, idx) => (
                        <span
                          key={`${idx}:${lbl}`}
                          className="rounded border border-zinc-800 bg-zinc-900/80 px-2 py-0.5 text-[11px] text-zinc-300"
                        >
                          {lbl}
                        </span>
                      ))}
                    </div>
                  )}
                  <div className="flex flex-wrap gap-2 pt-1">
                    <button
                      type="button"
                      disabled={filling}
                      onClick={() => { void handleAiFill(); }}
                      className="inline-flex items-center gap-1.5 rounded bg-sky-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50"
                    >
                      {filling ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />}
                      <span>{filling ? '正在按简历填写空白项…' : 'AI 辅助填写空白项'}</span>
                    </button>
                  </div>
                </div>
              )}

              {inspection.state === 'ready_for_human' && (
                <div className="flex items-start gap-2.5 rounded-lg border border-emerald-800/60 bg-emerald-950/25 p-3.5 leading-relaxed text-emerald-200">
                  <CheckCircle2 size={16} className="mt-0.5 shrink-0 text-emerald-400" />
                  <div>
                    <div className="font-medium text-emerald-100">官网页面已打开，请自行确认并提交</div>
                    <p className="mt-1 text-emerald-200/90">{inspection.message}</p>
                  </div>
                </div>
              )}

              {fillResult && (
                <div className="rounded-lg border border-emerald-800/60 bg-emerald-950/30 p-3.5 leading-relaxed text-emerald-200">
                  <div className="font-medium text-emerald-100">{fillResult.message}</div>
                  {fillResult.filledLabels.length > 0 && (
                    <div className="mt-1.5 text-[11px] text-emerald-300/90">
                      已填入字段：{fillResult.filledLabels.join('、')}
                    </div>
                  )}
                </div>
              )}

              <div className="flex items-center justify-between rounded border border-zinc-800/80 bg-zinc-900/40 px-3 py-2 text-[11px] text-zinc-400">
                <span className="truncate" title={inspection.currentUrl}>
                  当前页面：{inspection.currentUrl || target.url}
                </span>
                <a
                  href={target.url}
                  target="_blank"
                  rel="noreferrer"
                  className="ml-2 inline-flex shrink-0 items-center gap-1 text-sky-400 hover:underline"
                >
                  <span>原始链接</span>
                  <ExternalLink size={11} />
                </a>
              </div>
            </>
          ) : null}

          {error && (
            <div className="rounded-lg border border-red-900/60 bg-red-950/30 p-3 text-red-300">
              {error}
            </div>
          )}

          <div className="text-[11px] leading-relaxed text-zinc-500">
            说明：官网登录状态保存在独立浏览器配置中，首次填写简历后官网通常会记住你的在线简历；除你主动点击“AI 辅助填写空白项”外，其余核对与点击提交均由你本人操作。
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-800 px-5 py-3.5">
          <button
            type="button"
            disabled={opening || filling}
            onClick={() => { void runOpenOrRecheck(true); }}
            className="inline-flex items-center gap-1.5 rounded border border-zinc-800 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-900 disabled:opacity-45"
            title="当你在浏览器中完成登录或点开在线简历表单后，点击重新检测是否有空白项"
          >
            <RefreshCw size={12} className={opening ? 'animate-spin' : ''} />
            <span>重新检测当前页</span>
          </button>

          <div className="flex items-center gap-2">
            {onMarkSubmitted && (
              <button
                type="button"
                disabled={marking}
                onClick={() => { void handleMarkSubmitted(); }}
                className="inline-flex items-center gap-1.5 rounded bg-emerald-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
              >
                {marking ? <Loader2 size={12} className="animate-spin" /> : <CheckCircle2 size={13} />}
                <span>我已完成投递</span>
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-zinc-800 px-3.5 py-1.5 text-xs text-zinc-300 hover:bg-zinc-900"
            >
              关闭
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
