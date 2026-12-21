import { Building2, Check, ExternalLink, Globe, Loader2, Play, Plus, Trash2, X } from 'lucide-react';
import { useCallback, useEffect, useState } from 'react';
import { bossApi } from '../api';
import type { CareerSiteConfig, CareerSitePreset, CareerSitesResponse } from '../types';

export function CareerSitesModal({
  project,
  taskRunning,
  onClose,
  onStartedSync,
  onShowNotice,
}: {
  project: string;
  taskRunning: boolean;
  onClose: () => void;
  onStartedSync?: () => void;
  onShowNotice?: (message: string) => void;
}) {
  const [data, setData] = useState<CareerSitesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [syncing, setSyncing] = useState(false);
  const [error, setError] = useState('');
  const [customCompany, setCustomCompany] = useState('');
  const [customUrl, setCustomUrl] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await bossApi.getCareerSites(project);
      setData(res);
    } catch (err) {
      setError((err as Error).message || '加载招聘官网监测配置失败');
    } finally {
      setLoading(false);
    }
  }, [project]);

  useEffect(() => {
    void load();
  }, [load]);

  const sites = data?.sites || [];
  const presets = data?.presets || [];
  const existingIds = new Set(sites.map((s) => s.id));

  const handleAddPreset = async (preset: CareerSitePreset) => {
    if (existingIds.has(preset.id)) return;
    setBusyId(preset.id);
    setError('');
    try {
      const res = await bossApi.saveCareerSite({
        project,
        id: preset.id,
        name: preset.name,
        company: preset.company,
        connector: preset.connector,
        listUrl: preset.listUrl,
        enabled: true,
        useDirectionKeywords: true,
        useDirectionCities: true,
        maxItemsPerSync: 30,
      });
      setData(res);
    } catch (err) {
      setError((err as Error).message || '添加官网失败');
    } finally {
      setBusyId('');
    }
  };

  const handleAddCustom = async () => {
    const company = customCompany.trim();
    const listUrl = customUrl.trim();
    if (!company || !listUrl) return;
    setBusyId('custom');
    setError('');
    try {
      const res = await bossApi.saveCareerSite({
        project,
        name: company.endsWith('招聘') ? company : `${company}招聘`,
        company,
        connector: 'auto',
        listUrl,
        enabled: true,
        useDirectionKeywords: true,
        useDirectionCities: true,
        maxItemsPerSync: 30,
      });
      setData(res);
      setCustomCompany('');
      setCustomUrl('');
      onShowNotice?.(`已添加「${company}」招聘官网监测`);
    } catch (err) {
      setError((err as Error).message || '添加自定义招聘官网失败');
    } finally {
      setBusyId('');
    }
  };

  const handleToggleEnabled = async (site: CareerSiteConfig) => {
    setBusyId(site.id);
    setError('');
    try {
      const res = await bossApi.saveCareerSite({
        project,
        id: site.id,
        name: site.name,
        company: site.company,
        connector: site.connector,
        listUrl: site.listUrl,
        enabled: !site.enabled,
        useDirectionKeywords: site.useDirectionKeywords,
        useDirectionCities: site.useDirectionCities,
        maxItemsPerSync: site.maxItemsPerSync,
      });
      setData(res);
    } catch (err) {
      setError((err as Error).message || '更新状态失败');
    } finally {
      setBusyId('');
    }
  };

  const handleDelete = async (site: CareerSiteConfig) => {
    setBusyId(site.id);
    setError('');
    try {
      const res = await bossApi.deleteCareerSite(project, site.id);
      setData(res);
    } catch (err) {
      setError((err as Error).message || '删除失败');
    } finally {
      setBusyId('');
    }
  };

  const handleRunSync = async (siteIds?: string[]) => {
    if (taskRunning) {
      setError('当前已有后台任务正在运行，请等待完成或先终止当前任务后再启动官网巡检。');
      return;
    }
    setSyncing(true);
    setError('');
    try {
      const res = await bossApi.syncCareerSites({ project, siteIds: siteIds || [], headless: true });
      onShowNotice?.(`已启动 ${res.siteCount} 个招聘官网新岗位巡检，命中当前方向的岗位将实时流式入库并粗筛`);
      onStartedSync?.();
      onClose();
    } catch (err) {
      setError((err as Error).message || '启动官网巡检失败');
    } finally {
      setSyncing(false);
    }
  };

  const enabledCount = sites.filter((s) => s.enabled).length;
  const df = data?.directionFilters;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 px-4 py-6"
      onClick={onClose}
    >
      <div
        className="flex max-h-full w-full max-w-3xl flex-col overflow-hidden rounded-xl border border-zinc-800 bg-zinc-950 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-zinc-800 px-5 py-4">
          <div>
            <div className="flex items-center gap-2 text-base font-semibold text-zinc-100">
              <Globe size={17} className="text-sky-400" />
              <span>大厂与自定义招聘官网新岗位监测</span>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-zinc-400">
              巡检新放出的官网岗位并统一归入岗位列表。系统会自动复用当前求职方向的关键词、城市与岗位筛选词，自动过滤运营、客服等无关岗位。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded border border-zinc-800 p-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
          >
            <X size={16} />
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
          {df && (
            <div className="rounded-lg border border-sky-900/50 bg-sky-950/20 px-3.5 py-2.5 text-xs leading-relaxed text-zinc-300">
              <span className="font-medium text-sky-300">当前方向过滤条件：</span>
              <span>关键词 {df.keywords.length ? df.keywords.join(' / ') : '未设置'}</span>
              <span className="mx-2 text-zinc-600">·</span>
              <span>城市 {df.cities.length ? df.cities.join('、') : '不限'}</span>
              {df.blacklistKeywords.length > 0 && (
                <>
                  <span className="mx-2 text-zinc-600">·</span>
                  <span>排除词 {df.blacklistKeywords.slice(0, 6).join('、')}{df.blacklistKeywords.length > 6 ? '…' : ''}</span>
                </>
              )}
            </div>
          )}

          <div>
            <div className="mb-2 text-xs font-medium text-zinc-400">一键添加常用大厂招聘官网</div>
            <div className="flex flex-wrap gap-2">
              {presets.map((preset) => {
                const added = existingIds.has(preset.id);
                const isBusy = busyId === preset.id;
                return (
                  <button
                    key={preset.id}
                    type="button"
                    disabled={added || isBusy}
                    onClick={() => { void handleAddPreset(preset); }}
                    title={preset.description}
                    className={`inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium transition-colors ${
                      added
                        ? 'border-emerald-800/60 bg-emerald-950/25 text-emerald-300 cursor-default'
                        : 'border-zinc-800 bg-zinc-900/60 text-zinc-200 hover:border-sky-600 hover:bg-sky-950/30'
                    }`}
                  >
                    {isBusy ? <Loader2 size={12} className="animate-spin" /> : added ? <Check size={12} /> : <Plus size={12} />}
                    <span>{preset.company}</span>
                    {added && <span className="text-[10px] opacity-80">已添加</span>}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="rounded-lg border border-zinc-800 bg-zinc-900/35 p-3.5">
            <div className="mb-2 text-xs font-medium text-zinc-300">添加自定义企业招聘官网</div>
            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                type="text"
                value={customCompany}
                onChange={(e) => setCustomCompany(e.target.value)}
                placeholder="公司简称（如：米哈游 / 华为）"
                className="sm:w-44 rounded border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-zinc-200 outline-none focus:border-sky-500"
              />
              <input
                type="url"
                value={customUrl}
                onChange={(e) => setCustomUrl(e.target.value)}
                placeholder="粘贴官方社招岗位列表页链接（https://...）"
                className="flex-1 rounded border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-zinc-200 outline-none focus:border-sky-500"
              />
              <button
                type="button"
                onClick={() => { void handleAddCustom(); }}
                disabled={!customCompany.trim() || !customUrl.trim() || busyId === 'custom'}
                className="inline-flex items-center justify-center gap-1.5 rounded bg-sky-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-45"
              >
                {busyId === 'custom' ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />}
                <span>添加监测</span>
              </button>
            </div>
            <div className="mt-1.5 text-[11px] text-zinc-500">
              支持飞书招聘（*.jobs.feishu.cn）、Moka、北森及各类企业自建招聘官网列表页；网址中可选包含 {'{keyword}'} 占位符。
            </div>
          </div>

          <div>
            <div className="mb-2 flex items-center justify-between">
              <span className="text-xs font-medium text-zinc-400">
                当前监测列表（共 {sites.length} 个，已启用 {enabledCount} 个）
              </span>
            </div>

            {loading ? (
              <div className="flex items-center gap-2 py-8 text-xs text-zinc-500">
                <Loader2 size={14} className="animate-spin" />
                <span>正在加载已配置的官网列表…</span>
              </div>
            ) : sites.length === 0 ? (
              <div className="rounded-lg border border-dashed border-zinc-800 py-8 text-center text-xs text-zinc-500">
                尚未添加需要监测的招聘官网，可点击上方大厂快捷按钮或粘贴任意企业招聘网址。
              </div>
            ) : (
              <div className="space-y-2">
                {sites.map((site) => {
                  const isBusy = busyId === site.id;
                  return (
                    <div
                      key={site.id}
                      className={`flex flex-wrap items-center justify-between gap-3 rounded-lg border px-3.5 py-2.5 text-xs ${
                        site.enabled ? 'border-zinc-800 bg-zinc-900/45' : 'border-zinc-800/60 bg-zinc-950 opacity-65'
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <input
                            type="checkbox"
                            checked={site.enabled}
                            disabled={isBusy}
                            onChange={() => { void handleToggleEnabled(site); }}
                            className="accent-sky-500"
                            title={site.enabled ? '已启用巡检' : '已暂停巡检'}
                          />
                          <Building2 size={13} className="text-sky-400 shrink-0" />
                          <span className="font-medium text-zinc-100">{site.name}</span>
                          <span className="rounded border border-zinc-800 bg-zinc-950 px-1.5 py-0.5 text-[10px] text-zinc-400">
                            {site.company}官网
                          </span>
                          <a
                            href={site.listUrl}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 truncate text-[11px] text-zinc-500 hover:text-sky-400"
                            title={site.listUrl}
                          >
                            <span className="max-w-xs truncate">{site.listUrl}</span>
                            <ExternalLink size={10} />
                          </a>
                        </div>
                        <div className="mt-1 text-[11px] text-zinc-500">
                          {site.lastSyncAt ? (
                            <>
                              <span>上次巡检：{site.lastSyncAt}</span>
                              <span className="mx-1.5">·</span>
                              <span className="text-emerald-400">新增 {site.lastInsertedCount ?? 0} 条</span>
                              <span className="mx-1.5">·</span>
                              <span>方向匹配 {site.lastAdmittedCount ?? 0} 条</span>
                              <span className="mx-1.5">·</span>
                              <span>过滤无关岗位 {site.lastFilteredCount ?? 0} 条</span>
                            </>
                          ) : (
                            <span>尚未执行过巡检</span>
                          )}
                          {site.lastError && (
                            <span className="ml-2 text-amber-400">（异常：{site.lastError}）</span>
                          )}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5">
                        <button
                          type="button"
                          disabled={syncing || taskRunning}
                          onClick={() => { void handleRunSync([site.id]); }}
                          className="inline-flex items-center gap-1 rounded border border-sky-800/70 bg-sky-950/30 px-2.5 py-1 text-[11px] font-medium text-sky-300 hover:bg-sky-950/55 disabled:opacity-45"
                          title="单独巡检该官网最新岗位"
                        >
                          <Play size={11} />
                          <span>巡检</span>
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => { void handleDelete(site); }}
                          className="rounded border border-zinc-800 p-1 text-zinc-500 hover:border-red-900/70 hover:text-red-300"
                          title="移除该官网监测"
                        >
                          <Trash2 size={13} />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {error && (
            <div className="rounded-lg border border-red-900/60 bg-red-950/30 px-3.5 py-2.5 text-xs text-red-300">
              {error}
            </div>
          )}
        </div>

        <div className="flex items-center justify-between gap-3 border-t border-zinc-800 px-5 py-3.5">
          <span className="text-[11px] text-zinc-500">
            新发现的官网岗位会标记来源标签，并支持打开官网投递简历。
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="rounded border border-zinc-800 px-3.5 py-1.5 text-xs text-zinc-300 hover:bg-zinc-900"
            >
              关闭
            </button>
            <button
              type="button"
              disabled={enabledCount === 0 || syncing || taskRunning}
              onClick={() => { void handleRunSync(); }}
              className="inline-flex items-center gap-1.5 rounded bg-sky-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-45"
            >
              {syncing ? <Loader2 size={13} className="animate-spin" /> : <Play size={13} />}
              <span>立即巡检启用官网 ({enabledCount})</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
