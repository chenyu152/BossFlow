import {
  ArrowUpRight,
  CheckCircle2,
  Clock,
  ExternalLink,
  Filter,
  Globe,
  ListPlus,
  Loader2,
  MapPin,
  Pin,
  PinOff,
  Play,
  Plus,
  RefreshCw,
  Search,
  Square,
  Trash2,
  X,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { bossApi } from '../api';
import { JobDescription } from '../components/JobDescription';
import type {
  CareerConnectorType,
  CareerSiteConfig,
  CareerSitePreset,
  CareerSitesResponse,
  Job,
  PipelineItem,
  PipelineResponse,
  Status,
} from '../types';

type CompanyCardModel = {
  id: string;
  name: string;
  company: string;
  category: string;
  badge: string;
  citiesHint: string;
  description: string;
  recommended: boolean;
  connector: CareerConnectorType;
  listUrl: string;
  isCustom: boolean;
  saved: boolean;
  enabled: boolean;
  lastSyncAt: string;
  lastDiscoveredCount: number;
  lastAdmittedCount: number;
  lastFilteredCount: number;
  lastInsertedCount: number;
  lastError: string;
};

const BUILTIN_LOGO_PATHS: Record<string, string> = {
  tencent: '/logos/tencent.png',
  bytedance: '/logos/bytedance.ico',
  anker: '/logos/anker.png',
  xiaomi: '/logos/xiaomi.ico',
  lenovo: '/logos/lenovo.ico',
  huawei: '/logos/huawei.ico',
  alibaba: '/logos/alibaba.ico',
  dji: '/logos/dji.ico',
  antgroup: '/logos/antgroup.ico',
  baidu: '/logos/baidu.ico',
  meituan: '/logos/meituan.png',
  jd: '/logos/jd.png',
  xiaohongshu: '/logos/xiaohongshu.ico',
  kuaishou: '/logos/kuaishou.ico',
  netease: '/logos/netease.svg',
  mihoyo: '/logos/mihoyo.png',
  pinduoduo: '/logos/pinduoduo.png',
  oppo: '/logos/oppo.ico',
  vivo: '/logos/vivo.png',
  byd: '/logos/byd.ico',
  nio: '/logos/nio.svg',
  lixiang: '/logos/lixiang.png',
};

function CompanyLogo({
  id,
  company,
  badge,
  listUrl,
}: {
  id: string;
  company: string;
  badge: string;
  listUrl: string;
}) {
  const [failed, setFailed] = useState(false);

  const logoSrc = useMemo(() => {
    if (BUILTIN_LOGO_PATHS[id]) return BUILTIN_LOGO_PATHS[id];
    try {
      const origin = new URL(listUrl).origin;
      return `${origin}/favicon.ico`;
    } catch {
      return '';
    }
  }, [id, listUrl]);

  return (
    <div className="career-logo" title={company}>
      {logoSrc && !failed ? (
        <img
          src={logoSrc}
          alt={company}
          loading="lazy"
          onError={() => setFailed(true)}
        />
      ) : (
        <span className="career-logo__fallback">{badge || company.slice(0, 1)}</span>
      )}
    </div>
  );
}

export function CareerSites({
  project,
  jobs,
  pipeline,
  taskRunning,
  taskStatus,
  onStopTask,
  onRefreshJobs,
  onAddToPipeline,
  onOpenPipelineItem,
  onOpenMatchingRules,
  onOpenJobsForSource,
  onShowNotice,
}: {
  project: string;
  jobs: Job[];
  pipeline?: PipelineResponse | null;
  taskRunning: boolean;
  taskStatus?: Status;
  onStopTask?: () => void;
  onRefreshJobs: () => void;
  onAddToPipeline: (job: Job, autoFineReview: boolean) => void;
  onOpenPipelineItem?: (sourceKey: string) => void;
  onOpenMatchingRules?: () => void;
  onOpenJobsForSource?: (source: string) => void;
  onShowNotice?: (message: string) => void;
}) {
  const [data, setData] = useState<CareerSitesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [syncingAll, setSyncingAll] = useState(false);
  const [savingSchedule, setSavingSchedule] = useState(false);
  const [showScheduleModal, setShowScheduleModal] = useState(false);
  const [scheduleEnabledDraft, setScheduleEnabledDraft] = useState(false);
  const [scheduleModeDraft, setScheduleModeDraft] = useState<'daily_time' | 'interval_hours'>('daily_time');
  const [scheduleTimeDraft, setScheduleTimeDraft] = useState('09:00');
  const [scheduleIntervalDraft, setScheduleIntervalDraft] = useState('12');
  const [error, setError] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [categoryTab, setCategoryTab] = useState<string>('all');
  const [showAddCustomModal, setShowAddCustomModal] = useState(false);
  const [customCompany, setCustomCompany] = useState('');
  const [customUrl, setCustomUrl] = useState('');
  const [activeCompanyDrawerId, setActiveCompanyDrawerId] = useState<string>('');
  const [selectedDrawerJob, setSelectedDrawerJob] = useState<Job | null>(null);
  const [drawerJobSearch, setDrawerJobSearch] = useState('');
  const [drawerContextMenu, setDrawerContextMenu] = useState<{ x: number; y: number; job: Job } | null>(null);
  const drawerContextMenuRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async (silent = false) => {
    if (!project) return;
    if (!silent) setLoading(true);
    setError('');
    try {
      const res = await bossApi.getCareerSites(project);
      setData(res);
    } catch (err) {
      setError((err as Error).message || '加载招聘官网监测配置失败');
    } finally {
      if (!silent) setLoading(false);
    }
  }, [project]);

  useEffect(() => {
    void load();
  }, [load]);

  const onRefreshJobsRef = useRef(onRefreshJobs);
  onRefreshJobsRef.current = onRefreshJobs;
  const prevTaskRunningRef = useRef(taskRunning);

  useEffect(() => {
    const wasRunning = prevTaskRunningRef.current;
    prevTaskRunningRef.current = taskRunning;
    if (wasRunning && !taskRunning) {
      void load(true);
      onRefreshJobsRef.current();
    }
  }, [taskRunning, load]);

  useEffect(() => {
    if (!drawerContextMenu) return undefined;
    const onPointerDown = (e: MouseEvent) => {
      if (drawerContextMenuRef.current?.contains(e.target as Node)) return;
      setDrawerContextMenu(null);
    };
    const close = () => setDrawerContextMenu(null);
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setDrawerContextMenu(null); };
    window.addEventListener('mousedown', onPointerDown, true);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', close, true);
    return () => {
      window.removeEventListener('mousedown', onPointerDown, true);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', close, true);
    };
  }, [drawerContextMenu]);

  const handleDeleteOfficialJob = async (job: Job) => {
    if (!window.confirm(`确定删除官网岗位「${job.company} · ${job.title}」吗？`)) return;
    try {
      await bossApi.deleteJobs(project, [job.id]);
      if (selectedDrawerJob?.id === job.id) {
        setSelectedDrawerJob(null);
      }
      onShowNotice?.(`已删除岗位：${job.title}`);
      onRefreshJobs();
    } catch (err) {
      onShowNotice?.(`删除失败：${(err as Error).message}`);
    }
  };

  const handlePinOfficialJob = async (job: Job, pinned: boolean) => {
    try {
      await bossApi.pinJobs(project, [job.id], pinned);
      onShowNotice?.(pinned ? `已置顶：${job.title}` : `已取消置顶：${job.title}`);
      onRefreshJobs();
    } catch (err) {
      onShowNotice?.(`操作失败：${(err as Error).message}`);
    }
  };

  const pipelineByJobId = useMemo(() => {
    const map = new Map<number, PipelineItem>();
    for (const item of [...(pipeline?.pending || []), ...(pipeline?.processed || [])]) {
      if (item.project === project && item.jobId != null) {
        map.set(item.jobId, item);
      }
    }
    return map;
  }, [pipeline, project]);

  const jobsBySource = useMemo(() => {
    const map = new Map<string, Job[]>();
    for (const job of jobs) {
      if (!job.isOfficial) continue;
      const key = job.source || '';
      if (!key) continue;
      const bucket = map.get(key) || [];
      bucket.push(job);
      map.set(key, bucket);
    }
    for (const [, list] of map) {
      list.sort((a, b) => (b.score ?? -1) - (a.score ?? -1));
    }
    return map;
  }, [jobs]);

  const cards = useMemo<CompanyCardModel[]>(() => {
    const presets: CareerSitePreset[] = data?.presets || [];
    const savedSites: CareerSiteConfig[] = data?.sites || [];
    const savedById = new Map(savedSites.map((s) => [s.id, s]));
    const presetIds = new Set(presets.map((p) => p.id));

    const merged: CompanyCardModel[] = [];
    for (const p of presets) {
      const saved = savedById.get(p.id);
      merged.push({
        id: p.id,
        name: saved?.name || p.name,
        company: saved?.company || p.company,
        category: p.category || '互联网与AI',
        badge: p.badge || p.company.slice(0, 1),
        citiesHint: p.citiesHint || '',
        description: p.description,
        recommended: Boolean(p.recommended),
        connector: (saved?.connector || p.connector) as CareerConnectorType,
        listUrl: saved?.listUrl || p.listUrl,
        isCustom: false,
        saved: Boolean(saved),
        enabled: Boolean(saved?.enabled),
        lastSyncAt: saved?.lastSyncAt || '',
        lastDiscoveredCount: saved?.lastDiscoveredCount ?? 0,
        lastAdmittedCount: saved?.lastAdmittedCount ?? 0,
        lastFilteredCount: saved?.lastFilteredCount ?? 0,
        lastInsertedCount: saved?.lastInsertedCount ?? 0,
        lastError: saved?.lastError || '',
      });
    }

    for (const s of savedSites) {
      if (presetIds.has(s.id)) continue;
      merged.push({
        id: s.id,
        name: s.name,
        company: s.company,
        category: '自定义企业',
        badge: (s.company || s.name || '企').slice(0, 1).toUpperCase(),
        citiesHint: '',
        description: '自定义添加的企业官方社招岗位列表监测',
        recommended: false,
        connector: s.connector,
        listUrl: s.listUrl,
        isCustom: true,
        saved: true,
        enabled: Boolean(s.enabled),
        lastSyncAt: s.lastSyncAt || '',
        lastDiscoveredCount: s.lastDiscoveredCount ?? 0,
        lastAdmittedCount: s.lastAdmittedCount ?? 0,
        lastFilteredCount: s.lastFilteredCount ?? 0,
        lastInsertedCount: s.lastInsertedCount ?? 0,
        lastError: s.lastError || '',
      });
    }
    return merged;
  }, [data]);

  const enabledCards = useMemo(() => cards.filter((c) => c.enabled), [cards]);
  const totalOfficialJobs = useMemo(
    () => Array.from(jobsBySource.values()).reduce((sum, list) => sum + list.length, 0),
    [jobsBySource],
  );

  const visibleCards = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return cards.filter((card) => {
      const cardJobs = jobsBySource.get(`official:${card.id}`) || [];
      if (categoryTab === 'enabled' && !card.enabled) return false;
      if (categoryTab === 'has_jobs' && cardJobs.length === 0) return false;
      if (
        categoryTab !== 'all'
        && categoryTab !== 'enabled'
        && categoryTab !== 'has_jobs'
        && card.category !== categoryTab
      ) {
        return false;
      }
      if (q) {
        const hay = `${card.company} ${card.name} ${card.category} ${card.description} ${card.citiesHint}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [cards, categoryTab, jobsBySource, searchQuery]);

  const handleToggleCard = async (card: CompanyCardModel) => {
    setBusyId(card.id);
    setError('');
    try {
      const nextEnabled = !card.enabled;
      const res = await bossApi.saveCareerSite({
        project,
        id: card.id,
        name: card.name,
        company: card.company,
        connector: card.connector,
        listUrl: card.listUrl,
        enabled: nextEnabled,
        useDirectionKeywords: true,
        useDirectionCities: true,
        maxItemsPerSync: 30,
      });
      setData(res);
      onShowNotice?.(nextEnabled ? `已开启「${card.company}」官网新岗位监测` : `已暂停「${card.company}」官网监测`);
    } catch (err) {
      setError((err as Error).message || '更新官网监测状态失败');
    } finally {
      setBusyId('');
    }
  };

  const handleSyncSingle = async (card: CompanyCardModel) => {
    if (taskRunning) {
      onShowNotice?.('当前已有后台巡检或采集任务在运行，请等待完成或先点击顶部停止任务');
      return;
    }
    setBusyId(card.id);
    setError('');
    try {
      await bossApi.syncCareerSites({ project, siteIds: [card.id], headless: true });
      await load(true);
      onShowNotice?.(`已启动「${card.company}」招聘官网巡检，匹配当前方向的新岗位将实时入库`);
      onRefreshJobs();
      window.setTimeout(() => {
        void load(true);
        onRefreshJobs();
      }, 2200);
    } catch (err) {
      setError((err as Error).message || '启动官网巡检失败');
    } finally {
      setBusyId('');
    }
  };

  const handleSyncAllEnabled = async () => {
    if (taskRunning) {
      onShowNotice?.('当前已有后台任务在运行，请等待完成或先点击停止');
      return;
    }
    if (!enabledCards.length) {
      setError('请先在下方大厂卡片右上角开启至少 1 家要监测的官网（或点击“一键开启推荐大厂”）');
      return;
    }
    setSyncingAll(true);
    setError('');
    try {
      const res = await bossApi.syncCareerSites({ project, siteIds: [], headless: true });
      onShowNotice?.(`已启动 ${res.siteCount} 家大厂官网新岗位巡检，命中当前方向条件的新岗位将实时入库并粗筛`);
      onRefreshJobs();
    } catch (err) {
      setError((err as Error).message || '启动巡检失败');
    } finally {
      setSyncingAll(false);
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
      setShowAddCustomModal(false);
      onShowNotice?.(`已添加「${company}」官网卡片并开启监测`);
    } catch (err) {
      setError((err as Error).message || '添加自定义企业官网失败');
    } finally {
      setBusyId('');
    }
  };

  const handleDeleteCustom = async (card: CompanyCardModel) => {
    if (!window.confirm(`确定移除自定义官网「${card.company}」吗？（已采集入库的岗位不会丢失）`)) return;
    setBusyId(card.id);
    try {
      const res = await bossApi.deleteCareerSite(project, card.id);
      setData(res);
    } catch (err) {
      setError((err as Error).message || '移除失败');
    } finally {
      setBusyId('');
    }
  };

  const activeDrawerCard = useMemo(
    () => cards.find((c) => c.id === activeCompanyDrawerId) || null,
    [activeCompanyDrawerId, cards],
  );
  const activeDrawerJobs = useMemo(() => {
    if (!activeDrawerCard) return [];
    const list = [...(jobsBySource.get(`official:${activeDrawerCard.id}`) || [])].sort((a, b) => {
      const pa = a.pinned ? 1 : 0;
      const pb = b.pinned ? 1 : 0;
      if (pa !== pb) return pb - pa;
      return (b.score ?? -1) - (a.score ?? -1);
    });
    const q = drawerJobSearch.trim().toLowerCase();
    if (!q) return list;
    return list.filter((j) => `${j.title} ${j.city} ${j.desc}`.toLowerCase().includes(q));
  }, [activeDrawerCard, drawerJobSearch, jobsBySource]);

  const openScheduleModal = () => {
    const cur = data?.schedule;
    setScheduleEnabledDraft(Boolean(cur?.enabled));
    setScheduleModeDraft(cur?.mode === 'interval_hours' ? 'interval_hours' : 'daily_time');
    setScheduleTimeDraft(cur?.timeOfDay || '09:00');
    setScheduleIntervalDraft(String(cur?.intervalHours || 12));
    setShowScheduleModal(true);
  };

  const handleSaveSchedule = async () => {
    const parsedHours = Math.max(1, Math.min(168, Number(scheduleIntervalDraft) || 12));
    setSavingSchedule(true);
    setError('');
    try {
      const res = await bossApi.saveCareerSiteSchedule({
        project,
        enabled: scheduleEnabledDraft,
        mode: scheduleModeDraft,
        timeOfDay: scheduleTimeDraft || '09:00',
        intervalHours: parsedHours,
      });
      setData(res);
      setShowScheduleModal(false);
      onShowNotice?.(
        scheduleEnabledDraft
          ? (scheduleModeDraft === 'daily_time'
            ? `已开启定时巡检：每天 ${scheduleTimeDraft} 自动巡检已启用的招聘官网`
            : `已开启定时巡检：每隔 ${parsedHours} 小时自动巡检已启用的招聘官网`)
          : '已关闭定时巡检，改为仅手动触发',
      );
    } catch (err) {
      setError((err as Error).message || '保存定时巡检配置失败');
    } finally {
      setSavingSchedule(false);
    }
  };

  const df = data?.directionFilters;
  const schedule = data?.schedule;
  const scheduleButtonText = schedule?.enabled
    ? (schedule.mode === 'interval_hours'
      ? `每 ${schedule.intervalHours} 小时`
      : `每天 ${schedule.timeOfDay || '09:00'}`)
    : '未开启';

  return (
    <div className="career-page">
      {/* Clean Hero Header */}
      <section className="career-hero">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h2 className="career-hero__title">招聘官网</h2>
            <span className="career-hero__pill career-hero__pill--accent">
              内置 {cards.filter((c) => !c.isCustom).length} 家大厂 · 已启用 {enabledCards.length} 家
            </span>
            {totalOfficialJobs > 0 && (
              <span className="career-hero__pill career-hero__pill--success">
                已收录官网岗位 {totalOfficialJobs} 条
              </span>
            )}
            {schedule?.enabled && schedule.nextAutoRunAt && (
              <span className="career-hero__pill" title="应用保持运行时将按此周期自动后台巡检已启用的官网">
                <Clock size={11} />
                下次自动巡检：{schedule.nextAutoRunAt.slice(5, 16)}
              </span>
            )}
          </div>
          <p className="career-hero__desc">
            勾选关注的大厂或添加其他企业招聘官网。巡检自动按筛选条件过滤无关岗位，命中后直接入库并粗筛评分。
          </p>
          {df && (
            <div className="career-filter-strip">
              <span className="inline-flex items-center gap-1 font-medium text-indigo-400">
                <Filter size={12} />
                筛选条件：
              </span>
              <span className="career-filter-chip">
                关键词：{df.keywords.length ? df.keywords.join(' / ') : '未设置'}
              </span>
              <span className="career-filter-chip">
                城市：{df.cities.length ? df.cities.join('、') : '不限'}
              </span>
              {df.relevanceKeywords.length > 0 && (
                <span className="career-filter-chip" title="标题需包含其中任一目标词才会被收录；可在“调整筛选词”中修改或清空">
                  目标词：{df.relevanceKeywords.slice(0, 6).join(' / ')}{df.relevanceKeywords.length > 6 ? ` 等 ${df.relevanceKeywords.length} 项` : ''}
                </span>
              )}
              {df.blacklistKeywords.length > 0 && (
                <span className="career-filter-chip">
                  排除词：{df.blacklistKeywords.slice(0, 5).join('、')}{df.blacklistKeywords.length > 5 ? ` 等 ${df.blacklistKeywords.length} 项` : ''}
                </span>
              )}
              {onOpenMatchingRules && (
                <button
                  type="button"
                  onClick={onOpenMatchingRules}
                  className="text-xs font-medium text-indigo-400 hover:underline"
                >
                  调整筛选词
                </button>
              )}
            </div>
          )}
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={openScheduleModal}
            className={`career-btn${schedule?.enabled ? ' career-btn--soft' : ''}`}
            title="点击自定义设置定时自动巡检时间"
          >
            <Clock size={14} />
            <span>定时巡检 · {scheduleButtonText}</span>
          </button>
          <button
            type="button"
            onClick={() => setShowAddCustomModal(true)}
            className="career-btn"
          >
            <Plus size={14} />
            <span>添加其他企业官网</span>
          </button>
          {taskRunning && taskStatus === 'career-sync' && onStopTask ? (
            <button
              type="button"
              onClick={onStopTask}
              className="career-btn border-amber-600 bg-amber-600 text-white hover:bg-amber-500"
            >
              <Square size={13} />
              <span>停止官网巡检</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={syncingAll || taskRunning}
              onClick={() => { void handleSyncAllEnabled(); }}
              className="career-btn career-btn--primary"
            >
              {syncingAll ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
              <span>巡检已启用官网 ({enabledCards.length})</span>
            </button>
          )}
        </div>
      </section>

      {taskRunning && taskStatus === 'career-sync' && (
        <div className="flex items-center justify-between rounded-lg border border-indigo-700/40 bg-indigo-950/20 px-4 py-2.5 text-xs text-indigo-300">
          <div className="flex items-center gap-2">
            <Loader2 size={14} className="animate-spin" />
            <span>正在巡检大厂招聘官网新岗位 · 自动过滤无关岗位，命中岗位实时入库并粗筛评分…</span>
          </div>
          <button
            type="button"
            onClick={() => { onRefreshJobs(); void load(true); }}
            className="inline-flex items-center gap-1 font-medium hover:underline"
          >
            <RefreshCw size={12} />
            <span>刷新数据</span>
          </button>
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-red-900/50 bg-red-950/25 px-4 py-2.5 text-xs text-red-400">
          {error}
        </div>
      )}

      {/* Filter Tabs & Search */}
      <div className="career-toolbar">
        <div className="career-tabs">
          {[
            { key: 'all', label: `全部大厂 (${cards.length})` },
            { key: 'enabled', label: `已启用监测 (${enabledCards.length})` },
            { key: 'has_jobs', label: `有收录岗位 (${Array.from(jobsBySource.keys()).length})` },
            { key: '互联网与AI', label: '互联网与 AI' },
            { key: '智能硬件与终端', label: '智能硬件与终端' },
            { key: '智能汽车与机器人', label: '智能汽车与机器人' },
            ...(cards.some((c) => c.isCustom) ? [{ key: '自定义企业', label: '自定义企业' }] : []),
          ].map((tab) => (
            <button
              key={tab.key}
              type="button"
              onClick={() => setCategoryTab(tab.key)}
              className={`career-tab${categoryTab === tab.key ? ' career-tab--active' : ''}`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="career-search">
          <Search size={14} className="pointer-events-none absolute left-2.5 top-2 text-zinc-400" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="搜索大厂名称、业务、城市…"
          />
        </div>
      </div>

      {/* Company Cards Grid */}
      <div className="flex-1 min-h-0 overflow-y-auto pr-1">
        {loading ? (
          <div className="flex items-center justify-center gap-2 py-20 text-sm text-zinc-500">
            <Loader2 size={16} className="animate-spin" />
            <span>正在加载大厂官网卡片…</span>
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-3.5 md:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 pb-6">
            {visibleCards.map((card) => {
              const cardJobs = jobsBySource.get(`official:${card.id}`) || [];
              const highFitCount = cardJobs.filter((j) => (j.score ?? 0) >= 4.0).length;
              const isBusy = busyId === card.id;

              return (
                <article
                  key={card.id}
                  className={`career-card${card.enabled ? ' career-card--enabled' : ''}`}
                >
                  <div>
                    {/* Header: Real Brand Logo + Name + Sleek Toggle Switch */}
                    <div className="flex items-start justify-between gap-2.5">
                      <div className="flex min-w-0 items-center gap-3">
                        <CompanyLogo
                          id={card.id}
                          company={card.company}
                          badge={card.badge}
                          listUrl={card.listUrl}
                        />
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <h3 className="career-card__name truncate" title={card.company}>
                              {card.company}
                            </h3>
                            <span className="career-card__tag shrink-0">{card.category}</span>
                          </div>
                          {card.citiesHint ? (
                            <div className="career-card__cities truncate" title={card.citiesHint}>
                              <MapPin size={10} className="shrink-0" />
                              <span className="truncate">{card.citiesHint}</span>
                            </div>
                          ) : (
                            <div className="career-card__cities truncate" title={card.listUrl}>
                              <span className="truncate">{card.listUrl}</span>
                            </div>
                          )}
                        </div>
                      </div>

                      <div className="flex shrink-0 items-center gap-1.5 pt-0.5">
                        <button
                          type="button"
                          role="switch"
                          aria-checked={card.enabled}
                          disabled={isBusy}
                          onClick={() => { void handleToggleCard(card); }}
                          className={`career-switch${card.enabled ? ' career-switch--on' : ''}`}
                          title={card.enabled ? '已开启监测（点击暂停）' : '点击开启该官网新岗位监测'}
                        >
                          <span className="career-switch__thumb" />
                        </button>
                        {card.isCustom && (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => { void handleDeleteCustom(card); }}
                            className="career-btn career-btn--ghost !p-1 hover:!text-red-500"
                            title="移除自定义企业卡片"
                          >
                            <Trash2 size={13} />
                          </button>
                        )}
                      </div>
                    </div>

                    {/* Concise Description */}
                    <p className="career-card__desc" title={card.description}>
                      {card.description}
                    </p>

                    {/* Clean Status / Preview Strip */}
                    <div className="career-card__stats">
                      <div className="flex items-center justify-between gap-2">
                        <span className={cardJobs.length > 0 ? 'font-semibold text-indigo-500' : 'text-zinc-500'}>
                          已收录 {cardJobs.length} 个岗位
                        </span>
                        {highFitCount > 0 ? (
                          <span className="font-medium text-emerald-500">高匹配 {highFitCount}</span>
                        ) : card.lastSyncAt ? (
                          <span className="text-[10.5px] text-zinc-400">
                            {card.lastSyncAt.slice(5, 16)} · 过滤 {card.lastFilteredCount}
                          </span>
                        ) : (
                          <span className="text-[10.5px] text-zinc-400">
                            {card.enabled ? '待首次巡检' : '未开启监测'}
                          </span>
                        )}
                      </div>

                      {cardJobs.length > 0 && (
                        <div className="mt-2 space-y-1 border-t border-zinc-200/70 dark:border-zinc-800 pt-1.5">
                          {cardJobs.slice(0, 2).map((j) => (
                            <button
                              key={j.id}
                              type="button"
                              onClick={() => {
                                setActiveCompanyDrawerId(card.id);
                                setSelectedDrawerJob(j);
                              }}
                              className="flex w-full items-center justify-between gap-2 rounded px-1 py-0.5 text-left hover:bg-zinc-200/50 dark:hover:bg-zinc-800/60"
                            >
                              <span className="truncate font-medium text-zinc-800 dark:text-zinc-200">{j.title}</span>
                              <span className="shrink-0 text-[10.5px] text-zinc-500">
                                {j.city || '不限'}{j.score ? ` · ${j.score.toFixed(1)}` : ''}
                              </span>
                            </button>
                          ))}
                        </div>
                      )}

                      {card.lastError && (
                        <div className="mt-1 truncate text-[10.5px] text-amber-500" title={card.lastError}>
                          异常：{card.lastError}
                        </div>
                      )}
                    </div>
                  </div>

                  {/* Card Footer */}
                  <div className="mt-3.5 flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={isBusy || taskRunning}
                        onClick={() => { void handleSyncSingle(card); }}
                        className="career-btn career-btn--soft"
                        title={`立即巡检${card.company}官网最新放出的岗位`}
                      >
                        {isBusy ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} />}
                        <span>巡检</span>
                      </button>

                      <button
                        type="button"
                        onClick={() => {
                          setActiveCompanyDrawerId(card.id);
                          setDrawerJobSearch('');
                          setSelectedDrawerJob(cardJobs[0] || null);
                        }}
                        className="career-btn"
                      >
                        <span>查看岗位</span>
                        {cardJobs.length > 0 && (
                          <span className="rounded bg-indigo-500/15 px-1.5 text-[10.5px] font-semibold text-indigo-500">
                            {cardJobs.length}
                          </span>
                        )}
                      </button>
                    </div>

                    <a
                      href={card.listUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="career-btn career-btn--ghost"
                      title={`打开${card.company}官方招聘网站`}
                    >
                      <span>官网</span>
                      <ExternalLink size={11} />
                    </a>
                  </div>
                </article>
              );
            })}

            {/* Add Custom Company Tile */}
            <button
              type="button"
              onClick={() => setShowAddCustomModal(true)}
              className="career-add-tile"
            >
              <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50 dark:bg-zinc-900">
                <Plus size={18} />
              </div>
              <div className="text-sm font-semibold">添加其他企业招聘官网</div>
              <div className="max-w-[14rem] text-center text-[11.5px] leading-relaxed text-zinc-500">
                支持飞书招聘、Moka、北森及任意企业社招官网列表页
              </div>
            </button>
          </div>
        )}
      </div>

      {/* Company Official Jobs Drawer */}
      {activeDrawerCard && (
        <div
          className="fixed inset-x-0 bottom-0 top-12 z-50 flex justify-end bg-black/50 backdrop-blur-[1px]"
          onClick={() => setActiveCompanyDrawerId('')}
        >
          <div
            className="flex h-full w-full max-w-4xl flex-col border-l border-zinc-800 bg-zinc-950 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800 px-5 py-4">
              <div className="flex items-center gap-3">
                <CompanyLogo
                  id={activeDrawerCard.id}
                  company={activeDrawerCard.company}
                  badge={activeDrawerCard.badge}
                  listUrl={activeDrawerCard.listUrl}
                />
                <div>
                  <div className="flex items-center gap-2">
                    <h3 className="text-base font-semibold text-zinc-100">{activeDrawerCard.company} · 官网岗位</h3>
                    <span className="career-hero__pill career-hero__pill--accent">
                      共 {activeDrawerJobs.length} 条
                    </span>
                  </div>
                  <div className="mt-0.5 text-xs text-zinc-500">
                    已复用当前求职方向过滤无关岗位；点击「投递简历」前往官网投递。
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={taskRunning || busyId === activeDrawerCard.id}
                  onClick={() => { void handleSyncSingle(activeDrawerCard); }}
                  className="career-btn career-btn--soft"
                >
                  <RefreshCw size={12} />
                  <span>重新巡检</span>
                </button>
                {onOpenJobsForSource && activeDrawerJobs.length > 0 && (
                  <button
                    type="button"
                    onClick={() => {
                      const src = `official:${activeDrawerCard.id}`;
                      setActiveCompanyDrawerId('');
                      onOpenJobsForSource(src);
                    }}
                    className="career-btn"
                  >
                    <span>在岗位列表筛选</span>
                    <ArrowUpRight size={12} />
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => setActiveCompanyDrawerId('')}
                  className="career-btn !p-1.5"
                >
                  <X size={16} />
                </button>
              </div>
            </div>

            <div className="border-b border-zinc-800 px-5 py-2.5">
              <div className="career-search !w-80">
                <Search size={13} className="pointer-events-none absolute left-2.5 top-2 text-zinc-400" />
                <input
                  type="text"
                  value={drawerJobSearch}
                  onChange={(e) => setDrawerJobSearch(e.target.value)}
                  placeholder={`在${activeDrawerCard.company}官网岗位中搜索名称、城市、JD…`}
                />
              </div>
            </div>

            <div className="flex flex-1 min-h-0 overflow-hidden">
              {activeDrawerJobs.length === 0 ? (
                <div className="flex flex-1 flex-col items-center justify-center gap-3 p-8 text-center">
                  <Globe size={28} className="text-zinc-400" />
                  <div className="text-sm font-semibold text-zinc-200">
                    暂未收录到「{activeDrawerCard.company}」匹配当前方向的官网岗位
                  </div>
                  <p className="max-w-md text-xs leading-relaxed text-zinc-500">
                    点击下方按钮立即巡检该大厂官网最新放出的岗位，系统会自动过滤与当前方向无关的职位。
                  </p>
                  <div className="flex items-center gap-2 pt-1">
                    <button
                      type="button"
                      disabled={taskRunning}
                      onClick={() => { void handleSyncSingle(activeDrawerCard); }}
                      className="career-btn career-btn--primary"
                    >
                      <Play size={13} />
                      <span>立即巡检 {activeDrawerCard.company}</span>
                    </button>
                    <a
                      href={activeDrawerCard.listUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="career-btn"
                    >
                      <span>打开 {activeDrawerCard.company} 官网</span>
                      <ExternalLink size={12} />
                    </a>
                  </div>
                </div>
              ) : (
                <>
                  <div className="w-80 shrink-0 overflow-y-auto border-r border-zinc-800 p-2.5 space-y-2">
                    {activeDrawerJobs.map((j) => {
                      const selected = selectedDrawerJob?.id === j.id;
                      const pipeItem = pipelineByJobId.get(j.id);
                      return (
                        <button
                          key={j.id}
                          type="button"
                          onClick={() => setSelectedDrawerJob(j)}
                          onContextMenu={(event) => {
                            event.preventDefault();
                            const x = Math.min(event.clientX, window.innerWidth - 220);
                            const y = Math.min(event.clientY, window.innerHeight - 250);
                            setDrawerContextMenu({ x, y, job: j });
                          }}
                          className={`w-full rounded-lg border p-3 text-left transition-colors ${
                            selected
                              ? 'border-indigo-500 bg-indigo-950/25'
                              : 'border-zinc-800 bg-zinc-900/30 hover:border-zinc-700'
                          }`}
                        >
                          <div className="flex items-start gap-1.5">
                            {j.pinned && (
                              <span className="mt-0.5 inline-flex shrink-0 items-center gap-0.5 rounded border border-amber-800/70 bg-amber-950/35 px-1 py-0.2 text-[10px] font-medium text-amber-300">
                                <Pin size={9} />置顶
                              </span>
                            )}
                            <div className="text-xs font-semibold text-zinc-100 line-clamp-2">{j.title}</div>
                          </div>
                          <div className="mt-1 flex items-center justify-between text-[11px] text-zinc-400">
                            <span>
                              {j.city || '城市不限'}
                              {j.postedAt ? ` · 发布 ${j.postedAt.slice(5, 10)}` : ''}
                            </span>
                            {j.liveStatus === 'closed' ? (
                              <span className="font-medium text-red-400">已关闭</span>
                            ) : j.score ? (
                              <span className="font-mono text-indigo-400">粗筛 {j.score.toFixed(1)}</span>
                            ) : null}
                          </div>
                          {pipeItem && (
                            <div className="mt-1.5 inline-flex items-center gap-1 rounded border border-emerald-800/60 bg-emerald-950/30 px-1.5 py-0.5 text-[10px] text-emerald-300">
                              <CheckCircle2 size={10} />
                              <span>{pipeItem.decisionStatus === 'resume_sent' ? '已投递简历' : '已在候选池'}</span>
                            </div>
                          )}
                        </button>
                      );
                    })}
                  </div>

                  <div className="flex-1 overflow-y-auto p-5">
                    {selectedDrawerJob ? (
                      <div className="space-y-4">
                        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-800 pb-4">
                          <div>
                            <h4 className="text-base font-semibold text-zinc-100">{selectedDrawerJob.title}</h4>
                            <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-400">
                              <span>{selectedDrawerJob.company}</span>
                              <span>·</span>
                              <span>{selectedDrawerJob.city || '不限'}</span>
                              {selectedDrawerJob.postedAt && (
                                <>
                                  <span>·</span>
                                  <span>官网发布 {selectedDrawerJob.postedAt}</span>
                                </>
                              )}
                              {selectedDrawerJob.liveStatus === 'closed' && (
                                <span className="rounded border border-red-800/70 bg-red-950/35 px-1.5 py-0.5 text-[11px] font-medium text-red-300">
                                  已关闭
                                </span>
                              )}
                              {selectedDrawerJob.exp && (
                                <>
                                  <span>·</span>
                                  <span>{selectedDrawerJob.exp}</span>
                                </>
                              )}
                              {selectedDrawerJob.score && (
                                <span className="career-hero__pill career-hero__pill--accent">
                                  {selectedDrawerJob.fitLevel || '评分'} {selectedDrawerJob.score.toFixed(1)}
                                </span>
                              )}
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-2">
                            {selectedDrawerJob.url && (
                              <button
                                type="button"
                                onClick={() => window.open(selectedDrawerJob.url, '_blank', 'noopener,noreferrer')}
                                className="career-btn career-btn--primary"
                              >
                                <ExternalLink size={13} />
                                <span>投递简历</span>
                              </button>
                            )}
                            {pipelineByJobId.has(selectedDrawerJob.id) ? (
                              <button
                                type="button"
                                onClick={() => {
                                  const sk = pipelineByJobId.get(selectedDrawerJob.id)!.sourceKey;
                                  setActiveCompanyDrawerId('');
                                  onOpenPipelineItem?.(sk);
                                }}
                                className="career-btn career-btn--soft"
                              >
                                <CheckCircle2 size={13} />
                                <span>打开候选工作台</span>
                              </button>
                            ) : (
                              <button
                                type="button"
                                onClick={() => onAddToPipeline(selectedDrawerJob, true)}
                                className="career-btn"
                              >
                                <ListPlus size={13} />
                                <span>加入候选并精评</span>
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => { void handleDeleteOfficialJob(selectedDrawerJob); }}
                              className="career-btn !border-red-900/50 !text-red-400 hover:!bg-red-950/35"
                              title="从岗位库删除该岗位"
                            >
                              <Trash2 size={13} />
                              <span>删除</span>
                            </button>
                          </div>
                        </div>

                        <JobDescription text={selectedDrawerJob.desc} />
                      </div>
                    ) : null}
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Add Custom Career Site Modal */}
      {showAddCustomModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-[1px] px-4"
          onClick={() => setShowAddCustomModal(false)}
        >
          <div
            className="w-full max-w-lg rounded-xl border border-zinc-800 bg-zinc-950 p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-zinc-800 pb-3">
              <div className="text-base font-semibold text-zinc-100">添加自定义企业招聘官网卡片</div>
              <button
                type="button"
                onClick={() => setShowAddCustomModal(false)}
                className="career-btn !p-1"
              >
                <X size={16} />
              </button>
            </div>
            <div className="mt-4 space-y-3 text-xs">
              <label className="block space-y-1">
                <span className="text-zinc-400">企业名称 *</span>
                <input
                  type="text"
                  value={customCompany}
                  onChange={(e) => setCustomCompany(e.target.value)}
                  placeholder="例如：影石 Insta360 / 追觅科技 / 拓竹"
                  className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-500"
                />
              </label>
              <label className="block space-y-1">
                <span className="text-zinc-400">官方社招岗位列表页链接 *</span>
                <input
                  type="url"
                  value={customUrl}
                  onChange={(e) => setCustomUrl(e.target.value)}
                  placeholder="https://..."
                  className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-500"
                />
              </label>
              <p className="text-[11px] leading-relaxed text-zinc-500">
                支持飞书招聘（*.jobs.feishu.cn）、Moka（app.mokahr.com）、北森及各类企业自建社招官网；自动拉取目标网站图标作为卡片 Logo。
              </p>
            </div>
            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowAddCustomModal(false)}
                className="career-btn"
              >
                取消
              </button>
              <button
                type="button"
                disabled={!customCompany.trim() || !customUrl.trim() || busyId === 'custom'}
                onClick={() => { void handleAddCustom(); }}
                className="career-btn career-btn--primary"
              >
                {busyId === 'custom' ? <Loader2 size={13} className="animate-spin" /> : <Plus size={13} />}
                <span>创建卡片并开启监测</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Schedule Config Modal */}
      {showScheduleModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-[1px] px-4"
          onClick={() => setShowScheduleModal(false)}
        >
          <div
            className="w-full max-w-md rounded-xl border border-zinc-800 bg-zinc-950 p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-zinc-800 pb-3">
              <div className="flex items-center gap-2 text-base font-semibold text-zinc-100">
                <Clock size={16} className="text-indigo-400" />
                <span>设置招聘官网定时巡检</span>
              </div>
              <button
                type="button"
                onClick={() => setShowScheduleModal(false)}
                className="career-btn !p-1"
              >
                <X size={16} />
              </button>
            </div>

            <div className="mt-4 space-y-4 text-xs">
              <div className="flex items-center justify-between rounded-lg border border-zinc-800 bg-zinc-900/40 px-3.5 py-2.5">
                <div>
                  <div className="font-medium text-zinc-100">启用后台自动巡检</div>
                  <div className="mt-0.5 text-[11px] text-zinc-500">应用保持运行时，按设定时间自动巡检已开启的招聘官网</div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={scheduleEnabledDraft}
                  onClick={() => setScheduleEnabledDraft((v) => !v)}
                  className={`career-switch${scheduleEnabledDraft ? ' career-switch--on' : ''}`}
                >
                  <span className="career-switch__thumb" />
                </button>
              </div>

              <div className={`space-y-3 ${scheduleEnabledDraft ? '' : 'opacity-50 pointer-events-none'}`}>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setScheduleModeDraft('daily_time')}
                    className={`career-tab justify-center${scheduleModeDraft === 'daily_time' ? ' career-tab--active' : ''}`}
                  >
                    每天固定时间
                  </button>
                  <button
                    type="button"
                    onClick={() => setScheduleModeDraft('interval_hours')}
                    className={`career-tab justify-center${scheduleModeDraft === 'interval_hours' ? ' career-tab--active' : ''}`}
                  >
                    按固定间隔小时
                  </button>
                </div>

                {scheduleModeDraft === 'daily_time' ? (
                  <label className="block space-y-1.5">
                    <span className="text-zinc-400">每天巡检时间（24 小时制）</span>
                    <input
                      type="time"
                      value={scheduleTimeDraft}
                      onChange={(e) => setScheduleTimeDraft(e.target.value)}
                      className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-500"
                    />
                  </label>
                ) : (
                  <label className="block space-y-1.5">
                    <span className="text-zinc-400">每隔多少小时巡检一次（1 ~ 168 小时）</span>
                    <div className="flex items-center gap-2">
                      <input
                        type="number"
                        min={1}
                        max={168}
                        value={scheduleIntervalDraft}
                        onChange={(e) => setScheduleIntervalDraft(e.target.value)}
                        className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-500"
                      />
                      <span className="shrink-0 text-zinc-400">小时</span>
                    </div>
                  </label>
                )}
              </div>
            </div>

            <div className="mt-5 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowScheduleModal(false)}
                className="career-btn"
              >
                取消
              </button>
              <button
                type="button"
                disabled={savingSchedule}
                onClick={() => { void handleSaveSchedule(); }}
                className="career-btn career-btn--primary"
              >
                {savingSchedule && <Loader2 size={13} className="animate-spin" />}
                <span>保存定时设置</span>
              </button>
            </div>
          </div>
        </div>
      )}

      {drawerContextMenu && (() => {
        const j = drawerContextMenu.job;
        const pipeItem = pipelineByJobId.get(j.id);
        return (
          <div
            ref={drawerContextMenuRef}
            role="menu"
            style={{ left: drawerContextMenu.x, top: drawerContextMenu.y }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[85] min-w-48 rounded-lg border border-zinc-700 bg-zinc-950 p-1.5 text-xs text-zinc-200 shadow-2xl"
          >
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setDrawerContextMenu(null);
                void handlePinOfficialJob(j, !j.pinned);
              }}
              className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
            >
              {j.pinned ? <PinOff size={13} className="text-amber-300" /> : <Pin size={13} className="text-amber-300" />}
              <span>{j.pinned ? '取消置顶' : '置顶岗位'}</span>
            </button>
            {pipeItem ? (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setDrawerContextMenu(null);
                  setActiveCompanyDrawerId('');
                  onOpenPipelineItem?.(pipeItem.sourceKey);
                }}
                className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
              >
                <CheckCircle2 size={13} className="text-emerald-400" />
                <span>打开候选工作台</span>
              </button>
            ) : (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setDrawerContextMenu(null);
                  onAddToPipeline(j, true);
                }}
                className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
              >
                <ListPlus size={13} className="text-indigo-400" />
                <span>加入候选并精评</span>
              </button>
            )}
            {j.url && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setDrawerContextMenu(null);
                  window.open(j.url, '_blank', 'noopener,noreferrer');
                }}
                className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
              >
                <ExternalLink size={13} className="text-sky-400" />
                <span>打开招聘链接</span>
              </button>
            )}
            <div className="my-1 border-t border-zinc-800" />
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setDrawerContextMenu(null);
                void handleDeleteOfficialJob(j);
              }}
              className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-red-300 hover:bg-red-950/40"
            >
              <Trash2 size={13} />
              <span>删除岗位</span>
            </button>
          </div>
        );
      })()}
    </div>
  );
}
