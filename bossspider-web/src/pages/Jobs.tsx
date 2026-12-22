import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDownWideNarrow, ArrowUpRight, CheckCircle2, CheckSquare, Download, ExternalLink, Funnel, Globe, ListPlus, Loader2, MessageSquareText, MoreHorizontal, Pin, PinOff, Plus, RefreshCw, RotateCcw, Search, Send, ShieldCheck, Sparkles, Square, Trash2, Wand2, X } from 'lucide-react';
import { useAppTranslation } from '../i18n';
import { bossApi } from '../api';
import { BatchAutoGreetingDialog, describeBusyBrowserTask, type BatchGreetingCandidate } from '../components/BatchAutoGreetingDialog';
import { DetailItem } from '../components/DetailItem';
import { JobDescription } from '../components/JobDescription';
import type { BatchAutoGreetingRequest, BatchAutoGreetingResponse, Job, PipelineItem, PipelineResponse, Status } from '../types';

function parseTime(value?: string) {
  if (!value) return 0;
  const parsed = Date.parse(value.replace(' ', 'T'));
  return Number.isFinite(parsed) ? parsed : 0;
}

export function Jobs({
  project,
  jobs,
  total,
  search,
  setSearch,
  sortByScore,
  setSortByScore,
  onRefresh,
  onExport,
  onScoreJobs,
  onUpdateLiveStatus,
  scoringJobIds,
  taskRunning,
  selectedJobId,
  targetRequestId,
  onAddToPipeline,
  onQuickAddToPipeline,
  pipeline,
  onOpenPipelineItem,
  autoShortlist = true,
  onToggleAutoShortlist,
  accountActivityNewCount,
  taskStatus,
  onStartBatchAutoGreeting,
  onStopTask,
  onShowNotice,
  onOpenCareerSites,
  externalSourceFilter,
  onExternalSourceFilterApplied,
}: {
  project: string;
  jobs: Job[];
  total: number;
  search: string;
  setSearch: (value: string) => void;
  sortByScore: boolean;
  setSortByScore: (value: boolean | ((current: boolean) => boolean)) => void;
  onRefresh: () => void;
  onExport: () => void;
  onScoreJobs: (jobIds: number[]) => void;
  onUpdateLiveStatus: (jobIds?: number[], limit?: number) => void;
  scoringJobIds: number[];
  taskRunning: boolean;
  selectedJobId?: number | null;
  targetRequestId?: number;
  onAddToPipeline: (jobs: Job[], autoFineReview: boolean) => void;
  onQuickAddToPipeline?: (job: Job, autoFineReview: boolean) => void;
  pipeline?: PipelineResponse | null;
  onOpenPipelineItem?: (sourceKey: string) => void;
  autoShortlist?: boolean;
  onToggleAutoShortlist?: (enabled: boolean) => void;
  accountActivityNewCount?: number;
  taskStatus?: Status;
  onStartBatchAutoGreeting?: (body: BatchAutoGreetingRequest) => Promise<BatchAutoGreetingResponse | null>;
  onStopTask?: () => void;
  onShowNotice?: (message: string) => void;
  onOpenCareerSites?: () => void;
  externalSourceFilter?: string;
  onExternalSourceFilterApplied?: () => void;
}) {
  const { t } = useAppTranslation();
  const [selectedJob, setSelectedJob] = useState<Job | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(100);
  const [sourceFilter, setSourceFilter] = useState('all');
  const [cityFilter, setCityFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [scoreFilter, setScoreFilter] = useState('all');
  const [experienceFilter, setExperienceFilter] = useState('all');
  const [educationFilter, setEducationFilter] = useState('all');
  const [updateTimeSort, setUpdateTimeSort] = useState<'last_seen_desc' | 'last_seen_asc' | 'default'>('last_seen_desc');
  const [minAvgFilter, setMinAvgFilter] = useState('');
  const [commFilter, setCommFilter] = useState<'all' | 'uncontacted' | 'communicated'>('all');
  const [hideInPipeline, setHideInPipeline] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(true);
  const [showAddDialog, setShowAddDialog] = useState(false);
  const [batchGreetTargets, setBatchGreetTargets] = useState<Job[] | null>(null);
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; job: Job } | null>(null);
  const contextMenuRef = useRef<HTMLDivElement | null>(null);
  const [addForm, setAddForm] = useState({ title: '', company: '', city: '', salary: '', exp: '', edu: '', desc: '', url: '' });
  const [autoFineReview, setAutoFineReview] = useState(() => (
    window.localStorage.getItem('bossflow.jobs.autoFineReview') !== 'false'
  ));
  const dragStateRef = useRef<{
    active: boolean;
    anchorIndex: number;
    baseIds: Set<number>;
    moved: boolean;
    mode: 'add' | 'remove';
  }>({
    active: false,
    anchorIndex: -1,
    baseIds: new Set(),
    moved: false,
    mode: 'add',
  });
  const suppressRowClickRef = useRef(false);
  const appliedTargetRef = useRef('');
  const pagedTargetRef = useRef('');
  const [dragRange, setDragRange] = useState<{ start: number; end: number } | null>(null);

  const cityOptions = useMemo(
    () => Array.from(new Set(jobs.map((job) => job.city).filter(Boolean))).sort((a, b) => a.localeCompare(b, 'zh-CN')),
    [jobs],
  );
  const officialSourceOptions = useMemo(() => {
    const map = new Map<string, string>();
    for (const job of jobs) {
      if (job.isOfficial && job.source) {
        map.set(job.source, job.sourceLabel || `${job.company}官网`);
      }
    }
    return Array.from(map.entries());
  }, [jobs]);
  const officialJobCount = useMemo(() => jobs.filter((job) => job.isOfficial).length, [jobs]);
  const categoryOptions = useMemo(
    () => Array.from(new Set(jobs.flatMap((job) => job.cats.length ? job.cats : [job.tier]).filter(Boolean))).sort((a, b) => a.localeCompare(b, 'zh-CN')),
    [jobs],
  );
  const pipelineLookup = useMemo(() => {
    const byJobId = new Map<number, PipelineItem>();
    const byUrl = new Map<string, PipelineItem>();
    const allItems = [...(pipeline?.pending || []), ...(pipeline?.processed || [])];
    for (const item of allItems) {
      if (item.project === project && item.jobId != null) {
        byJobId.set(item.jobId, item);
      }
      if (item.url) {
        byUrl.set(item.url, item);
      }
    }
    return {
      find(job: Job): PipelineItem | undefined {
        return byJobId.get(job.id) || (job.url ? byUrl.get(job.url) : undefined);
      },
      totalInProject: byJobId.size,
    };
  }, [pipeline, project]);

  const getJobCommInfo = (job: Job, pipelineEntry?: PipelineItem) => {
    const pipeStage = pipelineEntry?.decisionStatus;
    const pipeComm = Boolean(
      pipelineEntry?.communicated
      || (pipeStage && ['greeted', 'replied', 'resume_sent', 'interviewing'].includes(pipeStage)),
    );
    const communicated = Boolean(job.communicated || pipeComm);
    const stage = pipeComm && pipeStage
      ? pipeStage
      : (job.communicationStage || (communicated ? 'greeted' : 'uncontacted'));
    if (!communicated) {
      return {
        communicated: false,
        stage: 'uncontacted',
        label: '未沟通',
        badgeClass: 'border-zinc-800 bg-zinc-900/60 text-zinc-500',
        detail: '尚未向该岗位发起沟通',
      };
    }
    const stageLabelMap: Record<string, string> = {
      greeted: '已打招呼',
      replied: 'HR已回复',
      resume_sent: '已发简历',
      interviewing: '面试中',
    };
    const label = stageLabelMap[stage] || '已沟通';
    const isAdvancing = stage === 'replied' || stage === 'resume_sent' || stage === 'interviewing';
    const badgeClass = isAdvancing
      ? 'border-emerald-800/70 bg-emerald-950/35 text-emerald-300'
      : 'border-cyan-800/70 bg-cyan-950/35 text-cyan-300';
    const srcText = job.communicationSource === 'boss_sync'
      ? '来自 BOSS 求职记录同步'
      : (pipelineEntry?.greetedAt || job.greetedAt)
        ? `沟通时间：${pipelineEntry?.greetedAt || job.greetedAt}`
        : '已记录沟通状态';
    return { communicated: true, stage, label, badgeClass, detail: srcText };
  };

  const hasActiveFilters = sourceFilter !== 'all'
    || cityFilter !== 'all'
    || categoryFilter !== 'all'
    || scoreFilter !== 'all'
    || experienceFilter !== 'all'
    || educationFilter !== 'all'
    || commFilter !== 'all'
    || updateTimeSort !== 'last_seen_desc'
    || hideInPipeline
    || Boolean(minAvgFilter);
  const activeFilterCount = [
    sourceFilter !== 'all',
    cityFilter !== 'all',
    categoryFilter !== 'all',
    scoreFilter !== 'all',
    experienceFilter !== 'all',
    educationFilter !== 'all',
    commFilter !== 'all',
    updateTimeSort !== 'last_seen_desc',
    hideInPipeline,
    Boolean(minAvgFilter),
  ].filter(Boolean).length;

  const observedStatusOf = (job: Job) => {
    if (job.recruitmentObservationStatus) return job.recruitmentObservationStatus;
    if (job.liveStatus === 'open') return 'open_observed';
    if (job.liveStatus === 'closed') return 'closed_observed';
    if (job.liveStatusRaw === 'login_required') return 'login_required';
    if (job.liveStatusRaw === 'captcha_required') return 'verification_required';
    if (job.liveStatusRaw === 'security_check') return 'security_check';
    if (job.liveStatus === 'unknown' || job.liveCheckedAt) return 'unknown_observed';
    return 'not_checked';
  };

  const shortTime = (value?: string) => {
    if (!value) return '';
    const match = value.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})/);
    if (match) return `${match[2]}-${match[3]} ${match[4]}:${match[5]}`;
    return value;
  };

  const compactDate = (value?: string) => {
    if (!value) return '';
    const match = value.match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (match) return `${match[2]}-${match[3]}`;
    return value;
  };

  const filteredJobs = useMemo(() => {
    const minAvg = Number(minAvgFilter);
    return jobs.filter((job) => {
      if (sourceFilter === 'boss' && job.isOfficial) return false;
      if (sourceFilter === 'official' && !job.isOfficial) return false;
      if (sourceFilter.startsWith('official:') && job.source !== sourceFilter) return false;
      const pipeEntry = pipelineLookup.find(job);
      const isComm = Boolean(
        job.communicated
        || pipeEntry?.communicated
        || (pipeEntry && ['greeted', 'replied', 'resume_sent', 'interviewing'].includes(pipeEntry.decisionStatus)),
      );
      if (commFilter === 'uncontacted' && isComm) return false;
      if (commFilter === 'communicated' && !isComm) return false;
      if (hideInPipeline && pipeEntry) return false;
      if (cityFilter !== 'all' && job.city !== cityFilter) return false;
      const categories = job.cats.length ? job.cats : [job.tier];
      if (categoryFilter !== 'all' && !categories.includes(categoryFilter)) return false;
      if (experienceFilter !== 'all' && (job.experienceRisk || 'unknown') !== experienceFilter) return false;
      if (educationFilter !== 'all' && (job.educationRisk || 'unknown') !== educationFilter) return false;
      if (minAvgFilter && Number.isFinite(minAvg) && job.avg < minAvg) return false;
      if (scoreFilter === 'unscored' && job.score) return false;
      if (scoreFilter === 'high' && (job.score ?? 0) < 4.0) return false;
      if (scoreFilter === 'review' && ((job.score ?? 0) < 3.5 || (job.score ?? 0) >= 4.0)) return false;
      if (scoreFilter === 'weak' && ((job.score ?? 0) >= 3.5 || !job.score)) return false;
      return true;
    });
  }, [categoryFilter, cityFilter, commFilter, educationFilter, experienceFilter, hideInPipeline, jobs, minAvgFilter, pipelineLookup, scoreFilter, sourceFilter]);

  const displayJobs = useMemo(() => {
    const pinnedFirst = (a: Job, b: Job) => {
      const pa = a.pinned ? 1 : 0;
      const pb = b.pinned ? 1 : 0;
      if (pa !== pb) return pb - pa;
      if (pa && pb) return parseTime(b.pinnedAt) - parseTime(a.pinnedAt);
      return 0;
    };
    if (sortByScore) return [...filteredJobs].sort((a, b) => pinnedFirst(a, b) || (b.score ?? -1) - (a.score ?? -1));
    if (updateTimeSort === 'last_seen_desc') return [...filteredJobs].sort((a, b) => pinnedFirst(a, b) || parseTime(b.lastSeen) - parseTime(a.lastSeen));
    if (updateTimeSort === 'last_seen_asc') return [...filteredJobs].sort((a, b) => pinnedFirst(a, b) || parseTime(a.lastSeen) - parseTime(b.lastSeen));
    return [...filteredJobs].sort((a, b) => pinnedFirst(a, b));
  }, [filteredJobs, sortByScore, updateTimeSort]);
  const totalPages = Math.max(1, Math.ceil(displayJobs.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pageStart = (safePage - 1) * pageSize;
  const pageEnd = Math.min(pageStart + pageSize, displayJobs.length);
  const pageJobs = displayJobs.slice(pageStart, pageEnd);
  const selectedJobs = jobs.filter((job) => selectedIds.has(job.id));
  const allVisibleSelected = pageJobs.length > 0 && pageJobs.every((job) => selectedIds.has(job.id));
  const visibleIds = pageJobs.map((job) => job.id);
  const allIds = displayJobs.map((job) => job.id);
  const scoringSet = new Set(scoringJobIds);
  const scoringVisible = visibleIds.some((id) => scoringSet.has(id));
  const scoringAll = allIds.some((id) => scoringSet.has(id));
  const scoringSelected = selectedJobs.some((job) => scoringSet.has(job.id));

  useEffect(() => {
    if (!externalSourceFilter) return;
    setFiltersOpen(true);
    setSourceFilter(externalSourceFilter);
    onExternalSourceFilterApplied?.();
  }, [externalSourceFilter, onExternalSourceFilterApplied]);

  useEffect(() => {
    if (!selectedJobId || !targetRequestId) return;
    const targetKey = `${targetRequestId}:${selectedJobId}`;
    if (appliedTargetRef.current === targetKey) return;
    const job = jobs.find((item) => item.id === selectedJobId);
    if (!job) return;
    appliedTargetRef.current = targetKey;
    setSourceFilter('all');
    setCityFilter('all');
    setCategoryFilter('all');
    setScoreFilter('all');
    setExperienceFilter('all');
    setEducationFilter('all');
    setUpdateTimeSort('last_seen_desc');
    setMinAvgFilter('');
    setSelectedJob(job);
  }, [jobs, selectedJobId, targetRequestId]);

  useEffect(() => {
    if (!externalSourceFilter) return;
    setFiltersOpen(true);
    setSourceFilter(externalSourceFilter);
    onExternalSourceFilterApplied?.();
  }, [externalSourceFilter, onExternalSourceFilterApplied]);

  useEffect(() => {
    if (!selectedJobId || !targetRequestId) return;
    const targetKey = `${targetRequestId}:${selectedJobId}`;
    if (pagedTargetRef.current === targetKey) return;
    const index = displayJobs.findIndex((job) => job.id === selectedJobId);
    if (index >= 0) {
      pagedTargetRef.current = targetKey;
      setPage(Math.floor(index / pageSize) + 1);
    }
  }, [displayJobs, pageSize, selectedJobId, targetRequestId]);

  useEffect(() => {
    if (selectedJob) {
      const updated = jobs.find((job) => job.id === selectedJob.id);
      setSelectedJob(updated || null);
    }
    setSelectedIds((current) => new Set([...current].filter((id) => jobs.some((job) => job.id === id))));
  }, [jobs, selectedJob]);

  useEffect(() => {
    setPage(1);
  }, [search, sortByScore, pageSize, sourceFilter, cityFilter, categoryFilter, scoreFilter, experienceFilter, educationFilter, commFilter, updateTimeSort, minAvgFilter, hideInPipeline]);

  useEffect(() => {
    setPage((current) => Math.min(current, totalPages));
  }, [totalPages]);

  useEffect(() => {
    window.localStorage.setItem('bossflow.jobs.autoFineReview', String(autoFineReview));
  }, [autoFineReview]);

  useEffect(() => {
    const stopDrag = () => {
      const drag = dragStateRef.current;
      if (!drag.active) return;
      if (drag.moved) {
        suppressRowClickRef.current = true;
        window.setTimeout(() => {
          suppressRowClickRef.current = false;
        }, 0);
      }
      dragStateRef.current = { active: false, anchorIndex: -1, baseIds: new Set(), moved: false, mode: 'add' };
      setDragRange(null);
    };

    window.addEventListener('mouseup', stopDrag);
    return () => window.removeEventListener('mouseup', stopDrag);
  }, []);

  useEffect(() => {
    if (!contextMenu) return undefined;
    const onPointerDown = (e: MouseEvent) => {
      if (contextMenuRef.current?.contains(e.target as Node)) return;
      setContextMenu(null);
    };
    const close = () => setContextMenu(null);
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setContextMenu(null); };
    window.addEventListener('mousedown', onPointerDown, true);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', close, true);
    return () => {
      window.removeEventListener('mousedown', onPointerDown, true);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', close, true);
    };
  }, [contextMenu]);

  const handleDeleteJobs = async (targets: Job[]) => {
    const ids = targets.map((j) => j.id);
    if (!ids.length) return;
    const msg = ids.length === 1
      ? `确定从岗位库中删除「${targets[0].company} · ${targets[0].title}」吗？`
      : `确定从岗位库中批量删除已选的 ${ids.length} 个岗位吗？`;
    if (!window.confirm(msg)) return;
    try {
      const res = await bossApi.deleteJobs(project, ids);
      setSelectedIds((prev) => {
        const next = new Set(prev);
        ids.forEach((id) => next.delete(id));
        return next;
      });
      if (selectedJob && ids.includes(selectedJob.id)) {
        setSelectedJob(null);
      }
      onShowNotice?.(`已删除 ${res.deleted} 个岗位`);
      onRefresh();
    } catch (err) {
      onShowNotice?.(`删除岗位失败：${(err as Error).message}`);
    }
  };

  const handlePinJobs = async (targets: Job[], pinned: boolean) => {
    const ids = targets.map((j) => j.id);
    if (!ids.length) return;
    try {
      await bossApi.pinJobs(project, ids, pinned);
      onShowNotice?.(pinned ? `已置顶 ${ids.length} 个岗位` : `已取消置顶 ${ids.length} 个岗位`);
      onRefresh();
    } catch (err) {
      onShowNotice?.(`更新置顶状态失败：${(err as Error).message}`);
    }
  };

  const toggleJob = (jobId: number) => {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (next.has(jobId)) next.delete(jobId);
      else next.add(jobId);
      return next;
    });
  };

  const toggleAllVisible = () => {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (allVisibleSelected) pageJobs.forEach((job) => next.delete(job.id));
      else pageJobs.forEach((job) => next.add(job.id));
      return next;
    });
  };

  const clearFilters = () => {
    setSourceFilter('all');
    setCityFilter('all');
    setCategoryFilter('all');
    setScoreFilter('all');
    setExperienceFilter('all');
    setEducationFilter('all');
    setCommFilter('all');
    setUpdateTimeSort('last_seen_desc');
    setMinAvgFilter('');
    setHideInPipeline(false);
  };

  const openBatchGreetingWithCheck = (targets: Job[]) => {
    if (taskRunning) {
      const msg = describeBusyBrowserTask(taskStatus);
      if (onShowNotice) onShowNotice(msg);
      else window.alert(msg);
      return;
    }
    setBatchGreetTargets(targets);
  };

  const batchDialogCandidates = useMemo<BatchGreetingCandidate[]>(() => {
    if (!batchGreetTargets) return [];
    return batchGreetTargets.map((job) => {
      const pipeEntry = pipelineLookup.find(job);
      const comm = getJobCommInfo(job, pipeEntry);
      const isClosed = observedStatusOf(job) === 'closed_observed' || pipeEntry?.liveStatus === 'closed';
      return {
        key: `job:${job.id}`,
        jobId: job.id,
        sourceKey: pipeEntry?.sourceKey,
        title: job.title,
        company: job.company,
        communicated: comm.communicated,
        isClosed,
        hasCustomDraft: Boolean(pipeEntry?.reportPath),
        score: pipeEntry?.llmScore ?? job.score ?? null,
        hasValidUrl: Boolean(job.url && job.url.includes('zhipin.com/job_detail/')),
      };
    });
  }, [batchGreetTargets, pipelineLookup]);

  const isInteractiveTarget = (target: EventTarget | null) => (
    target instanceof HTMLElement
    && Boolean(target.closest('button, a, input, select, textarea'))
  );

  const beginRowDrag = (event: React.MouseEvent, index: number) => {
    if (event.button !== 0 || isInteractiveTarget(event.target)) return;
    event.preventDefault();
    const job = pageJobs[index];
    dragStateRef.current = {
      active: true,
      anchorIndex: index,
      baseIds: new Set(selectedIds),
      moved: false,
      mode: job && selectedIds.has(job.id) ? 'remove' : 'add',
    };
  };

  const beginSelectionDrag = (event: React.MouseEvent, index: number) => {
    event.stopPropagation();
    if (event.button !== 0) return;
    event.preventDefault();
    const job = pageJobs[index];
    dragStateRef.current = {
      active: true,
      anchorIndex: index,
      baseIds: new Set(selectedIds),
      moved: false,
      mode: job && selectedIds.has(job.id) ? 'remove' : 'add',
    };
  };

  const updateRowDrag = (index: number) => {
    const drag = dragStateRef.current;
    if (!drag.active || drag.anchorIndex < 0) return;
    if (index === drag.anchorIndex && !drag.moved) return;
    drag.moved = true;
    const start = Math.min(drag.anchorIndex, index);
    const end = Math.max(drag.anchorIndex, index);
    setDragRange({ start, end });
    setSelectedIds(() => {
      const next = new Set(drag.baseIds);
      for (let cursor = start; cursor <= end; cursor += 1) {
        const job = pageJobs[cursor];
        if (!job) continue;
        if (drag.mode === 'add') next.add(job.id);
        else next.delete(job.id);
      }
      return next;
    });
  };

  const toggleSelectionCell = (event: React.MouseEvent, jobId: number) => {
    event.stopPropagation();
    if (suppressRowClickRef.current) return;
    toggleJob(jobId);
  };

  const openJobDetails = (job: Job) => {
    if (suppressRowClickRef.current) return;
    setSelectedJob(job);
  };

  const liveStatusText = (job: Job) => {
    const status = observedStatusOf(job);
    if (status === 'closed_observed') return t('jobs.liveClosed');
    if (job.isOfficial && job.postedAt) {
      return `发布 ${compactDate(job.postedAt)}`;
    }
    const day = compactDate(job.lastSeen);
    return day ? `${day} 更新` : t('jobs.liveRecentlySeen');
  };

  const liveStatusClass = (job: Job) => {
    const status = observedStatusOf(job);
    if (status === 'closed_observed') return 'border-red-900/70 bg-red-950/40 text-red-300';
    if (job.lastSeen) return 'border-emerald-900/70 bg-emerald-950/40 text-emerald-300';
    return 'border-zinc-800 bg-zinc-900 text-zinc-500';
  };

  const liveStatusTitle = (job: Job) => {
    const observedAt = job.recruitmentObservedAt || job.liveCheckedAt;
    return [
      job.postedAt ? `官网发布时间：${job.postedAt}` : '',
      job.lastSeen ? `${t('jobs.lastSeenAt')} ${job.lastSeen}` : '',
      observedAt ? `${t('jobs.liveCheckedAt')} ${observedAt}` : '',
    ]
      .filter(Boolean)
      .join('\n');
  };

  const updateAllLiveStatus = () => {
    if (!window.confirm(t('jobs.confirmUpdateAllLiveStatus'))) return;
    onUpdateLiveStatus(undefined);
  };

  const riskText = (risk?: string) => {
    if (risk === 'matched') return t('status.ok');
    if (risk === 'near') return t('status.near');
    if (risk === 'risk') return t('status.risk');
    return t('status.unknown');
  };

  return (
    <div className="jobs-page h-full flex flex-col relative">
      <div className="jobs-toolbar mb-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <div className="relative w-64">
            <Search className="absolute left-2.5 top-2 text-zinc-500" size={14} />
            <input
              type="text"
              value={search}
              onChange={(event) => setSearch(event.target.value)}
              onKeyDown={(event) => { if (event.key === 'Enter') onRefresh(); }}
              placeholder={t('jobs.searchPlaceholder')}
              className="w-full bg-zinc-900/50 border border-zinc-800 rounded text-sm pl-8 pr-3 py-1.5 text-zinc-200 outline-none focus:border-indigo-500 transition-colors"
            />
          </div>
          <button onClick={onRefresh} className="p-1.5 border border-zinc-800 rounded text-zinc-400 hover:text-zinc-200 hover:bg-zinc-900 transition-colors">
            <RefreshCw size={14} />
          </button>
          <button onClick={() => setShowAddDialog(true)} className="inline-flex items-center gap-1.5 rounded bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-500">
            <Plus size={14} />
            {t('jobs.addManual.button')}
          </button>
          <button type="button" onClick={() => window.dispatchEvent(new CustomEvent('bossflow:open-account-activity'))} className="relative inline-flex items-center gap-1.5 rounded border border-indigo-700/70 px-2.5 py-1.5 text-xs text-indigo-300 hover:bg-indigo-950/40" aria-label="BOSS 记录">
            <ListPlus size={14} />BOSS 记录{Boolean(accountActivityNewCount) && <span className="absolute -right-2 -top-2 rounded-full bg-rose-500 px-1.5 text-[10px] leading-4 text-white">{accountActivityNewCount! > 99 ? '99+' : accountActivityNewCount}</span>}
          </button>
          {onOpenCareerSites && (
            <button
              type="button"
              onClick={onOpenCareerSites}
              className="inline-flex items-center gap-1.5 rounded border border-sky-700/70 bg-sky-950/20 px-2.5 py-1.5 text-xs font-medium text-sky-300 hover:bg-sky-950/45 transition-colors"
              title="前往「官网监测」页面管理各大厂招聘官网卡片"
            >
              <Globe size={14} />
              <span>招聘官网</span>
              {officialJobCount > 0 && (
                <span className="rounded bg-sky-500/20 px-1.5 py-0.2 text-[10px] text-sky-200">{officialJobCount}</span>
              )}
            </button>
          )}
          <span className="text-xs text-zinc-500">
            {jobs.length >= total ? `${t('jobs.allJobs')} ${total.toLocaleString()}` : `${jobs.length.toLocaleString()} / ${total.toLocaleString()}`}
          </span>
          <button
            onClick={() => setFiltersOpen((value) => !value)}
            aria-pressed={filtersOpen}
            className={`flex items-center gap-2 px-3 py-1.5 text-sm font-medium border rounded transition-colors ${filtersOpen || hasActiveFilters ? 'border-indigo-700 bg-indigo-950/40 text-indigo-200' : 'border-zinc-800 text-zinc-300 hover:bg-zinc-900'}`}
          >
            <Funnel size={14} />
            {t('jobs.filters')}
            {activeFilterCount > 0 && <span className="text-indigo-100">({activeFilterCount})</span>}
          </button>
          <button
            onClick={() => onScoreJobs(visibleIds)}
            disabled={!visibleIds.length || scoringVisible}
            className="flex items-center gap-2 px-3 py-1.5 text-sm font-medium border border-zinc-800 text-zinc-300 hover:bg-zinc-900 disabled:opacity-40 rounded transition-colors"
          >
            {scoringVisible ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />}
            {t('jobs.scorePage')}
          </button>
          <button
            onClick={() => setSortByScore((value) => !value)}
            aria-pressed={sortByScore}
            className={`flex items-center gap-2 px-3 py-1.5 text-sm font-medium border rounded transition-colors ${sortByScore ? 'border-indigo-700 bg-indigo-950/40 text-indigo-200' : 'border-zinc-800 text-zinc-300 hover:bg-zinc-900'}`}
          >
            <ArrowDownWideNarrow size={14} />
            {t('jobs.scoreSort')}
          </button>
          <button
            type="button"
            onClick={() => setHideInPipeline((v) => !v)}
            aria-pressed={hideInPipeline}
            className={`inline-flex items-center gap-1.5 rounded border px-2.5 py-1.5 text-xs font-medium transition-colors ${hideInPipeline ? 'border-indigo-700 bg-indigo-950/40 text-indigo-200' : 'border-zinc-800 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200'}`}
            title="隐藏已加入候选岗位池的记录，专注浏览未处理底库"
          >
            仅看未入候选
          </button>
          {onStartBatchAutoGreeting && (
            <button
              type="button"
              onClick={() => openBatchGreetingWithCheck(selectedJobs.length > 0 ? selectedJobs : displayJobs)}
              disabled={!selectedJobs.length && !displayJobs.length}
              className={`inline-flex items-center gap-1.5 rounded px-3 py-1.5 text-xs font-medium text-white transition-colors disabled:opacity-45 ${taskRunning ? 'bg-emerald-600/80 hover:bg-emerald-600' : 'bg-emerald-600 hover:bg-emerald-500'}`}
              title={taskRunning ? describeBusyBrowserTask(taskStatus) : '对已勾选岗位（未勾选时按当前筛选结果）批量自动打招呼，自动跳过已沟通过的岗位'}
            >
              <Send size={13} />
              <span>{selectedJobs.length > 0 ? `批量打招呼 (${selectedJobs.length})` : '海投批量打招呼'}</span>
            </button>
          )}
          {onToggleAutoShortlist && (
            <label
              className="inline-flex cursor-pointer items-center gap-1.5 rounded border border-zinc-800 bg-zinc-900/40 px-2.5 py-1.5 text-xs text-zinc-300 hover:border-zinc-700"
              title="采集入库自动粗筛时，将「优先查看（≥4.0分）」的高匹配岗位自动加入候选岗位池"
            >
              <input
                type="checkbox"
                checked={autoShortlist}
                onChange={(e) => onToggleAutoShortlist(e.target.checked)}
                className="accent-indigo-500"
              />
              <Sparkles size={12} className="text-indigo-400" />
              <span>高匹配自动入候选</span>
            </label>
          )}
        </div>
        <details className="jobs-more-menu">
          <summary className="jobs-more-menu__trigger"><MoreHorizontal size={15} /><span>{t('more', { defaultValue: '更多' })}</span></summary>
          <div className="jobs-more-menu__panel">
            <button onClick={() => onScoreJobs(allIds)} disabled={!allIds.length || scoringAll}>
              {scoringAll ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />}{t('jobs.scoreAll')}
            </button>
            <button onClick={updateAllLiveStatus} disabled={taskRunning}><ShieldCheck size={14} />{t('jobs.updateAllLiveStatus')}</button>
            <button onClick={onExport}><Download size={14} />{t('jobs.exportExcel')}</button>
          </div>
        </details>
      </div>

      {selectedJobs.length > 0 && (
        <div className="jobs-selection-bar">
          <div><CheckSquare size={15} /><strong>{selectedJobs.length}</strong><span>{t('jobs.selected')}</span></div>
          <div className="jobs-selection-bar__actions">
            <label className="jobs-auto-review-toggle" title={t('jobs.autoFineReviewHint')}>
              <input
                type="checkbox"
                checked={autoFineReview}
                onChange={(event) => setAutoFineReview(event.target.checked)}
              />
              <span>{t('jobs.autoFineReview')}</span>
              <small>{t('jobs.autoFineReviewConcurrency')}</small>
            </label>
            <button onClick={() => onScoreJobs(selectedJobs.map((job) => job.id))} disabled={scoringSelected}>
              {scoringSelected ? <Loader2 size={14} className="animate-spin" /> : <Wand2 size={14} />}{t('jobs.scoreSelected')}
            </button>
            <button onClick={() => onUpdateLiveStatus(selectedJobs.map((job) => job.id))} disabled={taskRunning}><ShieldCheck size={14} />{t('jobs.updateSelectedLiveStatus')}</button>
            {onStartBatchAutoGreeting && (
              <button
                type="button"
                onClick={() => openBatchGreetingWithCheck(selectedJobs)}
                title={taskRunning ? describeBusyBrowserTask(taskStatus) : '自动跳过已沟通岗位；未精评岗位仅点击立即沟通发送 BOSS 默认招呼语'}
              >
                <Send size={14} />批量自动打招呼
              </button>
            )}
            <button onClick={() => onAddToPipeline(selectedJobs, autoFineReview)} className="jobs-selection-bar__primary"><ListPlus size={14} />{t('jobs.addSelected')}</button>
            <button
              type="button"
              onClick={() => { void handleDeleteJobs(selectedJobs); }}
              className="!border-red-900/60 !text-red-300 hover:!bg-red-950/40"
              title="从岗位库批量删除已选岗位"
            >
              <Trash2 size={14} />删除已选
            </button>
            <button onClick={() => setSelectedIds(new Set())}>{t('jobs.clear')}</button>
          </div>
        </div>
      )}

      {filtersOpen && (
        <div className="jobs-filterbar mb-3 flex flex-wrap items-center gap-2 rounded-md border border-zinc-800 bg-zinc-900/20 p-2 text-xs">
          <select
            value={sourceFilter}
            onChange={(event) => setSourceFilter(event.target.value)}
            className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          >
            <option value="all">全部来源</option>
            <option value="boss">BOSS直聘</option>
            <option value="official">全部官网岗位{officialJobCount > 0 ? ` (${officialJobCount})` : ''}</option>
            {officialSourceOptions.map(([srcKey, srcLabel]) => (
              <option key={srcKey} value={srcKey}>{srcLabel}</option>
            ))}
          </select>
          <select
            value={cityFilter}
            onChange={(event) => setCityFilter(event.target.value)}
            className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          >
            <option value="all">{t('jobs.allCities')}</option>
            {cityOptions.map((city) => <option key={city} value={city}>{city}</option>)}
          </select>
          <select
            value={categoryFilter}
            onChange={(event) => setCategoryFilter(event.target.value)}
            className="max-w-48 rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          >
            <option value="all">{t('jobs.allCategories')}</option>
            {categoryOptions.map((cat) => <option key={cat} value={cat}>{cat}</option>)}
          </select>
          <select
            value={scoreFilter}
            onChange={(event) => setScoreFilter(event.target.value)}
            className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          >
            <option value="all">{t('jobs.allScores')}</option>
            <option value="high">{t('jobs.highFitFilter')}</option>
            <option value="review">{t('jobs.worthReviewingFilter')}</option>
            <option value="weak">{t('jobs.weakFilter')}</option>
            <option value="unscored">{t('jobs.unscored')}</option>
          </select>
          <select
            value={experienceFilter}
            onChange={(event) => setExperienceFilter(event.target.value)}
            className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          >
            <option value="all">{t('jobs.allExp')}</option>
            <option value="matched">{t('jobs.expOk')}</option>
            <option value="near">{t('jobs.expNear')}</option>
            <option value="risk">{t('jobs.expRisk')}</option>
            <option value="unknown">{t('jobs.expUnknown')}</option>
          </select>
          <select
            value={educationFilter}
            onChange={(event) => setEducationFilter(event.target.value)}
            className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          >
            <option value="all">{t('jobs.allEdu')}</option>
            <option value="matched">{t('jobs.eduOk')}</option>
            <option value="near">{t('jobs.eduNear')}</option>
            <option value="risk">{t('jobs.eduRisk')}</option>
            <option value="unknown">{t('jobs.eduUnknown')}</option>
          </select>
          <select
            value={commFilter}
            onChange={(event) => setCommFilter(event.target.value as 'all' | 'uncontacted' | 'communicated')}
            className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          >
            <option value="all">全部沟通状态</option>
            <option value="uncontacted">仅看未沟通</option>
            <option value="communicated">已沟通过（含 BOSS 同步）</option>
          </select>
          <select
            value={updateTimeSort}
            onChange={(event) => setUpdateTimeSort(event.target.value as 'last_seen_desc' | 'last_seen_asc' | 'default')}
            className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          >
            <option value="last_seen_desc">{t('jobs.updateSortNewest')}</option>
            <option value="last_seen_asc">{t('jobs.updateSortOldest')}</option>
            <option value="default">{t('jobs.updateSortDefault')}</option>
          </select>
          <input
            type="number"
            min="0"
            value={minAvgFilter}
            onChange={(event) => setMinAvgFilter(event.target.value)}
            placeholder={t('jobs.minAvgK')}
            className="w-24 rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-zinc-300 outline-none focus:border-indigo-600"
          />
          {hasActiveFilters && (
            <button
              onClick={clearFilters}
              className="inline-flex items-center gap-1.5 rounded border border-zinc-800 px-2.5 py-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200 transition-colors"
            >
              <RotateCcw size={13} />
              {t('jobs.clearFilters')}
            </button>
          )}
        </div>
      )}

      {taskRunning && (
        <div className={`mb-2.5 flex items-center justify-between rounded border px-3 py-1.5 text-xs ${taskStatus === 'auto-greeting' ? 'border-emerald-800/60 bg-emerald-950/25 text-emerald-300' : 'border-indigo-800/60 bg-indigo-950/25 text-indigo-200'}`}>
          <div className="flex items-center gap-2">
            <Loader2 size={13} className={`animate-spin ${taskStatus === 'auto-greeting' ? 'text-emerald-400' : 'text-indigo-400'}`} />
            <span>
              {taskStatus === 'auto-greeting'
                ? '批量自动打招呼运行中 · 正在浏览器中逐个沟通并每 6 秒实时同步沟通标记（已聊过自动跳过）'
                : taskStatus === 'career-sync'
                  ? `招聘官网新岗位巡检中 · 自动复用当前方向过滤无关岗位，命中岗位实时入库并粗筛${autoShortlist ? '（高匹配自动入候选并精评）' : ''}`
                  : `采集中 · 新抓取岗位正在实时流式入库并自动完成本地粗筛${autoShortlist ? '（高匹配岗位自动入候选并后台自动精评）' : ''}`}
            </span>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-[11px] text-zinc-400">
              已沟通 {jobs.filter((j) => getJobCommInfo(j, pipelineLookup.find(j)).communicated).length} / 库内 {jobs.length} 条
            </span>
            {taskStatus === 'auto-greeting' && onStopTask && (
              <button
                type="button"
                onClick={onStopTask}
                className="rounded border border-amber-800/70 bg-amber-950/40 px-2 py-0.5 text-[11px] font-medium text-amber-300 hover:bg-amber-950/60"
              >
                停止打招呼
              </button>
            )}
          </div>
        </div>
      )}

      <div className="jobs-pagination mb-3 flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-500">
        <div>
          {t('jobs.showing')} {displayJobs.length ? pageStart + 1 : 0}-{pageEnd} / {displayJobs.length.toLocaleString()}
          {hasActiveFilters && <span className="ml-2 text-zinc-400">{t('jobs.filteredFrom')} {jobs.length.toLocaleString()}</span>}
          {selectedJobs.length > 0 && <span className="ml-2 text-indigo-300">{t('jobs.selected')} {selectedJobs.length}</span>}
        </div>
        <div className="flex items-center gap-2">
          <span>{t('jobs.rows')}</span>
          <select
            value={pageSize}
            onChange={(event) => setPageSize(Number(event.target.value))}
            className="rounded border border-zinc-800 bg-zinc-900 px-2 py-1 text-xs text-zinc-300 outline-none focus:border-indigo-600"
          >
            {[100, 200, 500].map((size) => (
              <option key={size} value={size}>{size}</option>
            ))}
          </select>
          <button
            onClick={() => setPage((current) => Math.max(1, current - 1))}
            disabled={safePage <= 1}
            className="rounded border border-zinc-800 px-2 py-1 text-zinc-300 hover:bg-zinc-900 disabled:opacity-40"
          >
            {t('jobs.prev')}
          </button>
          <span>{t('jobs.page')} {safePage} / {totalPages}</span>
          <button
            onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
            disabled={safePage >= totalPages}
            className="rounded border border-zinc-800 px-2 py-1 text-zinc-300 hover:bg-zinc-900 disabled:opacity-40"
          >
            {t('jobs.next')}
          </button>
        </div>
      </div>

      <div className="jobs-table-shell flex-1 min-h-0 border border-zinc-800 rounded-md bg-zinc-900/20 overflow-hidden flex">
        <div className="flex-1 min-w-0 overflow-y-auto overflow-x-hidden">
          <table className="w-full table-fixed text-left text-xs select-none">
            <colgroup>
              <col className="w-10" />
              <col className="w-[24%]" />
              <col className="w-[17%]" />
              <col className="w-[13%]" />
              <col className="w-[24%]" />
              <col className="w-[9%]" />
              <col className="w-[13%]" />
            </colgroup>
            <thead className="sticky top-0 bg-zinc-950 border-b border-zinc-800 shadow-sm z-10">
              <tr>
                <th className="font-medium text-zinc-400 w-10">
                  <button
                    onClick={toggleAllVisible}
                    className="flex h-full w-full items-center justify-center px-2.5 py-2.5 text-zinc-500 hover:bg-indigo-950/20 hover:text-zinc-200 transition-colors"
                    title={allVisibleSelected ? t('jobs.unselectVisibleJobs') : t('jobs.selectVisibleJobs')}
                  >
                    {allVisibleSelected ? <CheckSquare size={15} /> : <Square size={15} />}
                  </button>
                </th>
                <th className="px-3.5 py-2.5 font-medium text-zinc-400">{t('jobs.tableHeaders.title')} / 门槛</th>
                <th className="px-3.5 py-2.5 font-medium text-zinc-400">{t('jobs.tableHeaders.company')}</th>
                <th className="px-3.5 py-2.5 font-medium text-zinc-400">{t('jobs.tableHeaders.salary')}</th>
                <th className="px-3.5 py-2.5 font-medium text-zinc-400">{t('jobs.tableHeaders.score')}</th>
                <th className="px-3 py-2.5 font-medium text-zinc-400">{t('jobs.tableHeaders.liveStatus')}</th>
                <th className="px-3.5 py-2.5 font-medium text-zinc-400 text-right">沟通 / 候选跟进</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/50">
              {pageJobs.map((job, index) => {
                const isScoring = scoringSet.has(job.id);
                const pipelineEntry = pipelineLookup.find(job);
                const commInfo = getJobCommInfo(job, pipelineEntry);
                const meaningfulCat = (job.cats || []).find((c) => c && c !== '通用') || '';
                const subMeta = [job.city, job.exp, job.edu].filter(Boolean).join(' · ');
                const reasonsText = (job.reasons || []).slice(0, 2).join(' · ');
                return (
                <tr
                  key={job.id}
                  onContextMenu={(event) => {
                    event.preventDefault();
                    const x = Math.min(event.clientX, window.innerWidth - 220);
                    const y = Math.min(event.clientY, window.innerHeight - 250);
                    setContextMenu({ x, y, job });
                  }}
                  onMouseDown={(event) => beginRowDrag(event, index)}
                  onMouseEnter={() => updateRowDrag(index)}
                  onClick={() => openJobDetails(job)}
                  className={`jobs-table-row cursor-pointer transition-colors ${selectedJob?.id === job.id ? 'jobs-table-row--selected bg-zinc-800/60' : ''} ${isScoring ? 'jobs-table-row--processing bg-indigo-950/20' : ''} ${dragRange && index >= dragRange.start && index <= dragRange.end ? 'jobs-table-row--range bg-indigo-950/30' : ''}`}
                >
                  <td
                    onMouseDown={(event) => beginSelectionDrag(event, index)}
                    onMouseEnter={() => updateRowDrag(index)}
                    onClick={(event) => toggleSelectionCell(event, job.id)}
                    className="px-2.5 py-2.5 text-center text-zinc-500 hover:bg-indigo-950/25 hover:text-indigo-300 cursor-pointer transition-colors"
                    title={`#${pageStart + index + 1} (${t('jobs.dbId')}: ${job.id})`}
                  >
                    <span className="inline-flex text-zinc-500 transition-colors">
                      {selectedIds.has(job.id) ? <CheckSquare size={15} className="text-indigo-400" /> : <Square size={15} />}
                    </span>
                  </td>
                  <td className="px-3.5 py-2.5">
                    <div className="flex items-center gap-1.5 min-w-0">
                      {job.pinned && (
                        <span className="inline-flex shrink-0 items-center gap-0.5 rounded border border-amber-800/70 bg-amber-950/35 px-1.5 py-0.2 text-[10px] font-medium text-amber-300" title="已置顶">
                          <Pin size={10} />置顶
                        </span>
                      )}
                      <span className="font-medium text-[13px] text-zinc-100 truncate" title={job.title}>{job.title}</span>
                      {job.isNew && (
                        <span className="shrink-0 rounded bg-emerald-500/15 px-1.5 py-0.2 text-[10px] font-semibold text-emerald-400">
                          新
                        </span>
                      )}
                    </div>
                    <div className="mt-0.5 text-[11px] text-zinc-500 truncate" title={subMeta}>
                      {subMeta || '-'}
                    </div>
                  </td>
                  <td className="px-3.5 py-2.5">
                    <div className="text-zinc-200 truncate" title={job.company}>{job.company}</div>
                    {(job.isOfficial || meaningfulCat) && (
                      <div className="mt-0.5 flex flex-wrap items-center gap-1">
                        {job.isOfficial && (
                          <span className="inline-flex items-center rounded border border-sky-800/70 bg-sky-950/35 px-1.5 py-0.2 text-[10px] font-medium text-sky-300">
                            {job.sourceLabel || '官网'}
                          </span>
                        )}
                        {meaningfulCat && (
                          <span className="jobs-category-badge text-[10px]" title={meaningfulCat}>{meaningfulCat}</span>
                        )}
                      </div>
                    )}
                  </td>
                  <td className="px-3.5 py-2.5">
                    <div className="font-medium text-emerald-400 truncate" title={job.salary}>{job.salary || '-'}</div>
                    {job.avg > 0 && (
                      <div className="mt-0.5 text-[11px] text-zinc-500 truncate">均薪 {job.avg.toFixed(1)}K</div>
                    )}
                  </td>
                  <td className="px-3.5 py-2.5">
                    {isScoring ? (
                      <span className="inline-flex items-center gap-1.5 rounded bg-indigo-950/60 px-2 py-1 text-indigo-300">
                        <Loader2 size={12} className="animate-spin" />
                        {t('jobs.scoring')}
                      </span>
                    ) : job.scoringVersion && job.score ? (
                      <div className="min-w-0" title={reasonsText}>
                        <div className="flex items-center gap-1.5">
                          <span className={`jobs-fit-badge ${job.fitLevel === '优先查看' ? 'jobs-fit-badge--high' : job.fitLevel === '可以看看' ? 'jobs-fit-badge--review' : 'jobs-fit-badge--weak'}`}>
                            <span className="jobs-fit-badge__label">{job.fitLevel}</span>
                          </span>
                          <span className="text-[11px] font-mono text-zinc-400">{job.score.toFixed(1)}</span>
                        </div>
                        {reasonsText && (
                          <div className="mt-1 truncate text-[11px] text-zinc-500">
                            {reasonsText}
                          </div>
                        )}
                      </div>
                    ) : (
                      <span className="text-xs text-zinc-500">{job.score ? t('jobs.scoringOutdated') : '待粗筛'}</span>
                    )}
                  </td>
                  <td className="px-3 py-2.5">
                    <span className={`inline-flex whitespace-nowrap rounded border px-1.5 py-0.5 text-[10px] ${liveStatusClass(job)}`} title={liveStatusTitle(job)}>
                      {liveStatusText(job)}
                    </span>
                  </td>
                  <td className="px-3.5 py-2.5 text-right" onClick={(e) => e.stopPropagation()}>
                    <div className="inline-flex flex-col items-end gap-1">
                      {commInfo.communicated && (
                        <span
                          className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] font-medium ${commInfo.badgeClass}`}
                          title={commInfo.detail}
                        >
                          <MessageSquareText size={10} />
                          <span>{commInfo.label}</span>
                        </span>
                      )}
                      {pipelineEntry ? (
                        <button
                          type="button"
                          onClick={() => onOpenPipelineItem?.(pipelineEntry.sourceKey)}
                          className="inline-flex items-center gap-1 rounded border border-emerald-800/60 bg-emerald-950/25 px-2 py-1 text-[11px] font-medium text-emerald-300 hover:bg-emerald-950/45 transition-colors"
                          title="已在候选岗位池，点击直接跳转查看详情与精评"
                        >
                          <CheckCircle2 size={11} />
                          <span>已在候选{pipelineEntry.llmScore ? ` ${pipelineEntry.llmScore.toFixed(1)}` : ''}</span>
                          <ArrowUpRight size={11} />
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => (onQuickAddToPipeline ? onQuickAddToPipeline(job, autoFineReview) : onAddToPipeline([job], autoFineReview))}
                          className="inline-flex items-center gap-1 rounded border border-indigo-700/70 bg-indigo-950/30 px-2.5 py-1 text-[11px] font-medium text-indigo-200 hover:bg-indigo-950/55 hover:border-indigo-500 transition-colors"
                          title={autoFineReview ? '一键加入候选岗位并在后台自动启动精评' : '一键加入候选岗位池'}
                        >
                          <ListPlus size={12} />
                          <span>{autoFineReview ? '加入并精评' : '加入候选'}</span>
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {selectedJob && (
          <div className="w-[30rem] border-l border-zinc-800 bg-zinc-950 flex flex-col shrink-0">
            <div className="flex items-center justify-between p-4 border-b border-zinc-800">
              <h3 className="font-semibold text-zinc-100">{t('jobs.jobDetails')}</h3>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => { void handleDeleteJobs([selectedJob]); }}
                  className="rounded border border-red-900/60 p-1 text-red-400 hover:bg-red-950/40"
                  title="删除该岗位"
                >
                  <Trash2 size={14} />
                </button>
                <button onClick={() => setSelectedJob(null)} className="text-zinc-500 hover:text-zinc-300">
                  <X size={16} />
                </button>
              </div>
            </div>
            <div className="p-4 flex-1 overflow-y-auto space-y-5">
              {(() => {
                const detailComm = getJobCommInfo(selectedJob, pipelineLookup.find(selectedJob));
                return (
                  <div className="flex items-center justify-between rounded border border-zinc-800 bg-zinc-900/50 px-3 py-2.5 text-xs">
                    <div>
                      <div className="text-zinc-500">沟通进度</div>
                      <div className="mt-0.5 text-[11px] text-zinc-400">{detailComm.detail}</div>
                    </div>
                    <span className={`inline-flex items-center gap-1 rounded border px-2 py-1 text-xs font-medium ${detailComm.badgeClass}`}>
                      <MessageSquareText size={12} />
                      <span>{detailComm.label}</span>
                    </span>
                  </div>
                );
              })()}
              <div className="flex gap-2">
                <button
                  onClick={() => onAddToPipeline([selectedJob], autoFineReview)}
                  className="flex-1 flex items-center justify-center gap-2 px-3 py-2 text-sm font-medium bg-indigo-600 hover:bg-indigo-500 text-white rounded transition-colors"
                >
                  <ListPlus size={15} />
                  {t('jobs.addToPipeline')}
                </button>
                {selectedJob.isOfficial ? (
                  selectedJob.url && (
                    <button
                      type="button"
                      onClick={() => window.open(selectedJob.url, '_blank', 'noopener,noreferrer')}
                      className="flex items-center justify-center gap-1.5 rounded bg-sky-600 px-3 py-2 text-sm font-medium text-white hover:bg-sky-500 transition-colors"
                      title="打开该企业招聘官网投递页面"
                    >
                      <ExternalLink size={14} />
                      <span>投递简历</span>
                    </button>
                  )
                ) : (
                  onStartBatchAutoGreeting && !getJobCommInfo(selectedJob, pipelineLookup.find(selectedJob)).communicated && observedStatusOf(selectedJob) !== 'closed_observed' && (
                    <button
                      type="button"
                      onClick={() => openBatchGreetingWithCheck([selectedJob])}
                      className={`flex items-center justify-center gap-1.5 rounded px-3 py-2 text-sm font-medium text-white transition-colors ${taskRunning ? 'bg-emerald-600/80 hover:bg-emerald-600' : 'bg-emerald-600 hover:bg-emerald-500'}`}
                      title={taskRunning ? describeBusyBrowserTask(taskStatus) : '对该岗位自动发起打招呼（未精评时触发 BOSS 默认招呼语）'}
                    >
                      <Send size={14} />
                      <span>自动打招呼</span>
                    </button>
                  )
                )}
              </div>
              <label className="flex cursor-pointer items-start gap-2 rounded border border-zinc-800 bg-zinc-900/50 px-3 py-2 text-xs text-zinc-400">
                <input
                  type="checkbox"
                  checked={autoFineReview}
                  onChange={(event) => setAutoFineReview(event.target.checked)}
                  className="mt-0.5 accent-indigo-500"
                />
                <span>
                  <strong className="block text-zinc-200">{t('jobs.autoFineReview')}</strong>
                  <span className="mt-0.5 block leading-relaxed">{t('jobs.autoFineReviewHint')}</span>
                </span>
              </label>
              <button
                onClick={() => onUpdateLiveStatus([selectedJob.id])}
                disabled={taskRunning}
                className="w-full flex items-center justify-center gap-2 px-3 py-2 text-sm font-medium border border-cyan-900/70 text-cyan-200 hover:bg-cyan-950/40 disabled:opacity-40 rounded transition-colors"
              >
                <ShieldCheck size={15} />
                {t('jobs.updateLiveStatus')}
              </button>
              <div className="rounded border border-zinc-800 bg-zinc-900/50 p-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs text-zinc-500">{t('jobs.liveStatus')}</span>
                  <span className={`inline-flex rounded border px-2 py-1 text-xs ${liveStatusClass(selectedJob)}`}>{liveStatusText(selectedJob)}</span>
                </div>
                {selectedJob.postedAt && (
                  <div className="mt-2 text-xs text-zinc-400">官网发布时间：{selectedJob.postedAt}</div>
                )}
                {selectedJob.lastSeen && (
                  <div className="mt-1 text-xs text-zinc-500">{t('jobs.lastSeenAt')} {selectedJob.lastSeen}</div>
                )}
                {(selectedJob.recruitmentObservedAt || selectedJob.liveCheckedAt) && (
                  <div className="mt-1 text-xs text-zinc-500">{t('jobs.liveCheckedAt')} {selectedJob.recruitmentObservedAt || selectedJob.liveCheckedAt}</div>
                )}
              </div>
              {selectedJob.score ? (
                <div className="rounded border border-zinc-800 bg-zinc-900/50 p-3">
                  <div className="flex items-center justify-between">
                    <span className="text-xs text-zinc-500">{t('jobs.scoreThisJob')}</span>
                    <span className="text-sm font-semibold text-zinc-100">{selectedJob.fitLevel || t('jobs.scoringOutdated')}</span>
                  </div>
                  <div className="mt-2 grid grid-cols-2 gap-2 text-xs text-zinc-400">
                    <div>{t('jobs.coverage')} {selectedJob.keywordCoverage?.coverage ?? selectedJob.coverage ?? '-'}%</div>
                    <div>{t('pipeline.confidence')} {selectedJob.confidence || '-'}</div>
                    <div>{t('pipeline.experience')} {riskText(selectedJob.experienceRisk)}</div>
                    <div>{t('pipeline.education')} {riskText(selectedJob.educationRisk)}</div>
                  </div>
                  {!!selectedJob.reasons?.length && <div className="mt-3 text-xs leading-relaxed text-zinc-400"><div className="mb-1 text-zinc-500">{t('jobs.scoringReasons')}</div>{selectedJob.reasons.slice(0, 3).map((reason) => <div key={reason}>· {reason}</div>)}</div>}
                </div>
              ) : (
                <button
                  onClick={() => onScoreJobs([selectedJob.id])}
                  disabled={scoringSet.has(selectedJob.id)}
                  className="w-full flex items-center justify-center gap-2 px-3 py-2 text-sm font-medium border border-zinc-800 text-zinc-300 hover:bg-zinc-900 disabled:opacity-40 rounded transition-colors"
                >
                  {scoringSet.has(selectedJob.id) ? <Loader2 size={15} className="animate-spin" /> : <Wand2 size={15} />}
                  {t('jobs.scoreThisJob')}
                </button>
              )}
              <DetailItem label={t('jobs.tableHeaders.title')} value={selectedJob.title} strong />
              <div className="grid grid-cols-2 gap-4">
                <DetailItem label={t('jobs.tableHeaders.company')} value={selectedJob.company} />
                <DetailItem label={t('jobs.tableHeaders.city')} value={selectedJob.city} />
                <DetailItem label={t('jobs.tableHeaders.salary')} value={selectedJob.salary} accent />
                <DetailItem label={t('pipeline.avgSalary')} value={`${selectedJob.avg.toFixed(1)}k`} />
                <DetailItem label={t('pipeline.experience')} value={selectedJob.exp} />
                <DetailItem label={t('pipeline.education')} value={selectedJob.edu} />
              </div>
              <div>
                <div className="text-xs text-zinc-500 mb-1">{t('jobs.tableHeaders.category')}</div>
                <div className="flex flex-wrap gap-1.5">
                  {(selectedJob.cats.length ? selectedJob.cats : [selectedJob.tier]).map((cat) => (
                    <span key={cat} className="px-2 py-1 rounded bg-zinc-800 text-zinc-300 text-xs">{cat}</span>
                  ))}
                </div>
              </div>
              <JobDescription text={selectedJob.desc} />
              {selectedJob.url && (
                <div>
                  <a href={selectedJob.url} target="_blank" rel="noreferrer" className="text-xs text-indigo-400 hover:underline">
                    {t('jobs.viewOriginalLink')}
                  </a>
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {showAddDialog && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70" onClick={() => setShowAddDialog(false)}>
          <div className="w-full max-w-lg rounded-lg border border-zinc-800 bg-zinc-950 p-6 shadow-2xl" onClick={e => e.stopPropagation()}>
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-base font-semibold text-zinc-100">{t('jobs.addManual.title')}</h3>
              <button onClick={() => setShowAddDialog(false)} className="text-zinc-400 hover:text-zinc-200"><X size={18} /></button>
            </div>
            <div className="space-y-3">
              <div className="grid grid-cols-2 gap-3">
                <label className="space-y-1 col-span-2">
                  <span className="text-xs text-zinc-500">{t('jobs.addManual.titleLabel')}</span>
                  <input value={addForm.title} onChange={e => setAddForm({...addForm, title: e.target.value})} placeholder={t('jobs.addManual.titlePlaceholder')} className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600" />
                </label>
                <label className="space-y-1 col-span-2">
                  <span className="text-xs text-zinc-500">{t('jobs.addManual.companyLabel')}</span>
                  <input value={addForm.company} onChange={e => setAddForm({...addForm, company: e.target.value})} placeholder={t('jobs.addManual.companyPlaceholder')} className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600" />
                </label>
                <label className="space-y-1">
                  <span className="text-xs text-zinc-500">{t('jobs.addManual.cityLabel')}</span>
                  <input value={addForm.city} onChange={e => setAddForm({...addForm, city: e.target.value})} placeholder={t('jobs.addManual.cityPlaceholder')} className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600" />
                </label>
                <label className="space-y-1">
                  <span className="text-xs text-zinc-500">{t('jobs.addManual.salaryLabel')}</span>
                  <input value={addForm.salary} onChange={e => setAddForm({...addForm, salary: e.target.value})} placeholder={t('jobs.addManual.salaryPlaceholder')} className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600" />
                </label>
                <label className="space-y-1">
                  <span className="text-xs text-zinc-500">{t('jobs.addManual.expLabel')}</span>
                  <input value={addForm.exp} onChange={e => setAddForm({...addForm, exp: e.target.value})} className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600" />
                </label>
                <label className="space-y-1">
                  <span className="text-xs text-zinc-500">{t('jobs.addManual.eduLabel')}</span>
                  <input value={addForm.edu} onChange={e => setAddForm({...addForm, edu: e.target.value})} className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600" />
                </label>
              </div>
              <label className="space-y-1">
                <span className="text-xs text-zinc-500">{t('jobs.addManual.descLabel')}</span>
                <textarea value={addForm.desc} onChange={e => setAddForm({...addForm, desc: e.target.value})} rows={4} className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600 resize-none" />
              </label>
              <label className="space-y-1">
                <span className="text-xs text-zinc-500">{t('jobs.addManual.urlLabel')}</span>
                <input value={addForm.url} onChange={e => setAddForm({...addForm, url: e.target.value})} className="w-full rounded border border-zinc-800 bg-zinc-900 px-3 py-2 text-sm text-zinc-200 outline-none focus:border-indigo-600" />
              </label>
            </div>
            <div className="flex justify-end gap-3 mt-5">
              <button onClick={() => setShowAddDialog(false)} className="rounded border border-zinc-800 px-4 py-2 text-sm text-zinc-300 hover:bg-zinc-900">{t('jobs.addManual.cancel')}</button>
              <button
                onClick={async () => {
                  if (!addForm.title.trim() || !addForm.company.trim()) return;
                  try {
                    await bossApi.createJob(project, addForm);
                    setShowAddDialog(false);
                    setAddForm({ title: '', company: '', city: '', salary: '', exp: '', edu: '', desc: '', url: '' });
                    onRefresh();
                  } catch (e) {
                    alert((e as Error).message);
                  }
                }}
                disabled={!addForm.title.trim() || !addForm.company.trim()}
                className="rounded bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {t('jobs.addManual.save')}
              </button>
            </div>
          </div>
        </div>
      )}
      {batchGreetTargets && onStartBatchAutoGreeting && (
        <BatchAutoGreetingDialog
          project={project}
          candidates={batchDialogCandidates}
          onClose={() => setBatchGreetTargets(null)}
          onStart={onStartBatchAutoGreeting}
        />
      )}
      {contextMenu && (() => {
        const targetIsMulti = selectedIds.has(contextMenu.job.id) && selectedIds.size > 1;
        const targets = targetIsMulti ? selectedJobs : [contextMenu.job];
        const suffix = targets.length > 1 ? `（已选 ${targets.length} 项）` : '';
        const allPinned = targets.every((j) => j.pinned);
        const pipeEntry = pipelineLookup.find(contextMenu.job);
        return (
          <div
            ref={contextMenuRef}
            role="menu"
            style={{ left: contextMenu.x, top: contextMenu.y }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[80] min-w-48 rounded-lg border border-zinc-700 bg-zinc-950 p-1.5 text-xs text-zinc-200 shadow-2xl"
          >
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setContextMenu(null);
                void handlePinJobs(targets, !allPinned);
              }}
              className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
            >
              {allPinned ? <PinOff size={13} className="text-amber-300" /> : <Pin size={13} className="text-amber-300" />}
              <span>{allPinned ? `取消置顶${suffix}` : `置顶岗位${suffix}`}</span>
            </button>
            {pipeEntry && targets.length === 1 ? (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setContextMenu(null);
                  onOpenPipelineItem?.(pipeEntry.sourceKey);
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
                  setContextMenu(null);
                  onAddToPipeline(targets, autoFineReview);
                }}
                className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
              >
                <ListPlus size={13} className="text-indigo-400" />
                <span>加入候选岗位{suffix}</span>
              </button>
            )}
            {contextMenu.job.url && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  const u = contextMenu.job.url;
                  setContextMenu(null);
                  window.open(u, '_blank', 'noopener,noreferrer');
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
                setContextMenu(null);
                void handleDeleteJobs(targets);
              }}
              className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-red-300 hover:bg-red-950/40"
            >
              <Trash2 size={13} />
              <span>删除岗位{suffix}</span>
            </button>
          </div>
        );
      })()}
    </div>
  );
}
