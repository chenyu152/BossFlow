import { ArrowDownWideNarrow, BookOpenText, BrainCircuit, CheckSquare, ExternalLink, FileText, Loader2, MessageSquareText, PanelLeftClose, PanelLeftOpen, Pin, PinOff, RefreshCw, Send, Square, Trash2, X } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { BatchAutoGreetingDialog, describeBusyBrowserTask, type BatchGreetingCandidate } from '../components/BatchAutoGreetingDialog';
import { JobWorkspace } from '../components/JobWorkspace';
import { useGreetingDraftEditor } from '../hooks/useGreetingDraftEditor';
import { useJobWorkspaceArtifacts } from '../hooks/useJobWorkspaceArtifacts';
import { useSelectedPipelineItem } from '../hooks/useSelectedPipelineItem';
import type {
  BatchAutoGreetingRequest,
  BatchAutoGreetingResponse,
  DecisionStatus,
  EvidenceClassification,
  EvidenceCoverage,
  EvidenceItem,
  EvidenceItemInput,
  EvidenceMutationResponse,
  EvidenceOverviewResponse,
  EvidenceRequirement,
  GreetingAutoSendRequest,
  GreetingDraftResponse,
  GreetingDraftStatus,
  GreetingPreflightResponse,
  GreetingPrepareResponse,
  InterviewPrepResponse,
  Job,
  PipelineItem,
  PipelineReportResponse,
  PipelineResponse,
  ResumeNavigationTarget,
  ResumeSuggestionResponse,
  Status,
} from '../types';
import { useAppTranslation } from '../i18n';
import { buildRequirementUnits } from '../utils/requirementLogic';

function getDecisionLabel(status: DecisionStatus, t: (key: string) => string): string {
  const map: Record<DecisionStatus, string> = {
    needs_llm: 'pipeline.decisionStatus.needs_llm',
    needs_review: 'pipeline.decisionStatus.needs_review',
    ready_to_greet: 'pipeline.decisionStatus.ready_to_greet',
    greeted: 'pipeline.decisionStatus.greeted',
    replied: 'pipeline.decisionStatus.replied',
    resume_sent: 'pipeline.decisionStatus.resume_sent',
    interviewing: 'pipeline.decisionStatus.interviewing',
    skipped: 'pipeline.decisionStatus.skipped',
    archived: 'pipeline.decisionStatus.archived',
  };
  return t(map[status] || status);
}

const STATUS_CLASSES: Record<DecisionStatus, { badge: string; active: string; idle: string }> = {
  needs_llm: {
    badge: 'pipeline-status pipeline-status--info',
    active: 'pipeline-status-control pipeline-status-control--info is-active',
    idle: 'pipeline-status-control pipeline-status-control--info',
  },
  needs_review: {
    badge: 'pipeline-status pipeline-status--pending',
    active: 'pipeline-status-control pipeline-status-control--pending is-active',
    idle: 'pipeline-status-control pipeline-status-control--pending',
  },
  ready_to_greet: {
    badge: 'pipeline-status pipeline-status--success',
    active: 'pipeline-status-control pipeline-status-control--success is-active',
    idle: 'pipeline-status-control pipeline-status-control--success',
  },
  greeted: {
    badge: 'pipeline-status pipeline-status--info',
    active: 'pipeline-status-control pipeline-status-control--info is-active',
    idle: 'pipeline-status-control pipeline-status-control--info',
  },
  replied: {
    badge: 'pipeline-status pipeline-status--success',
    active: 'pipeline-status-control pipeline-status-control--success is-active',
    idle: 'pipeline-status-control pipeline-status-control--success',
  },
  resume_sent: {
    badge: 'pipeline-status pipeline-status--success',
    active: 'pipeline-status-control pipeline-status-control--success is-active',
    idle: 'pipeline-status-control pipeline-status-control--success',
  },
  interviewing: {
    badge: 'pipeline-status pipeline-status--info',
    active: 'pipeline-status-control pipeline-status-control--info is-active',
    idle: 'pipeline-status-control pipeline-status-control--info',
  },
  skipped: {
    badge: 'pipeline-status pipeline-status--risk',
    active: 'pipeline-status-control pipeline-status-control--risk is-active',
    idle: 'pipeline-status-control pipeline-status-control--risk',
  },
  archived: {
    badge: 'pipeline-status pipeline-status--neutral',
    active: 'pipeline-status-control pipeline-status-control--neutral is-active',
    idle: 'pipeline-status-control pipeline-status-control--neutral',
  },
};

function statusBadgeClass(status: DecisionStatus) {
  return STATUS_CLASSES[status]?.badge || 'pipeline-status pipeline-status--neutral';
}

type EvidenceReadiness = 'ready' | 'needs_confirmation' | 'hard_gap' | 'unassessed';

type EvidenceReadinessSummary = {
  status: EvidenceReadiness;
  requirementCount: number;
  supportedCount: number;
  pendingDecisionCount: number;
  confirmedHardGapCount: number;
};

const EVIDENCE_READINESS_ORDER: Record<EvidenceReadiness, number> = {
  hard_gap: 0,
  needs_confirmation: 1,
  unassessed: 2,
  ready: 3,
};

function getEvidenceReadiness(
  item: PipelineItem,
  requirements: EvidenceRequirement[],
  coverageByRequirement: Map<string, EvidenceCoverage>,
): EvidenceReadinessSummary {
  const requirementCount = requirements.length || item.requirementCount || 0;
  const hasAssessment = requirements.length > 0 || Boolean(item.requirementAssessedAt);
  if (!hasAssessment || !requirementCount) {
    return {
      status: 'unassessed',
      requirementCount: 0,
      supportedCount: 0,
      pendingDecisionCount: 0,
      confirmedHardGapCount: 0,
    };
  }

  if (!requirements.length) {
    const pendingDecisionCount = Math.max(0, item.unresolvedRequirementCount || 0);
    return {
      status: pendingDecisionCount ? 'needs_confirmation' : 'ready',
      requirementCount,
      supportedCount: item.supportedRequirementCount || 0,
      pendingDecisionCount,
      confirmedHardGapCount: 0,
    };
  }

  const units = buildRequirementUnits(requirements);
  const unitStates = units.map((unit) => {
    const coverages = unit.requirements
      .map((requirement) => coverageByRequirement.get(requirement.requirementId))
      .filter((coverage): coverage is EvidenceCoverage => Boolean(coverage));
    const supported = coverages.filter((coverage) => coverage.coverageStatus === 'supported').length;
    const confirmedAbsent = coverages.filter(
      (coverage) => coverage.coverageStatus === 'user_confirmed_absent',
    ).length;
    const isSupported = supported >= unit.minimumSatisfied;
    const isRequired = unit.requirements.some((requirement) => requirement.importance === 'required');
    const isHardGap = isRequired
      && !isSupported
      && unit.requirements.length - confirmedAbsent < unit.minimumSatisfied;
    return { isSupported, isHardGap };
  });
  const supportedCount = unitStates.filter((state) => state.isSupported).length;
  const pendingDecisionCount = unitStates.filter((state) => !state.isSupported && !state.isHardGap).length;
  const confirmedHardGapCount = unitStates.filter((state) => state.isHardGap).length;

  return {
    status: confirmedHardGapCount
      ? 'hard_gap'
      : pendingDecisionCount
        ? 'needs_confirmation'
        : 'ready',
    requirementCount: units.length,
    supportedCount,
    pendingDecisionCount,
    confirmedHardGapCount,
  };
}

function evidenceReadinessClass(status: EvidenceReadiness) {
  return {
    ready: 'evidence-readiness evidence-readiness--success',
    needs_confirmation: 'evidence-readiness evidence-readiness--pending',
    hard_gap: 'evidence-readiness evidence-readiness--risk',
    unassessed: 'evidence-readiness evidence-readiness--neutral',
  }[status];
}

export function Pipeline({
  pipeline,
  evidenceOverview,
  evidenceLoading,
  evidenceError,
  onClassifyEvidenceCoverage,
  onCreateEvidenceItem,
  onUpdateEvidenceItem,
  onConfirmEvidenceItem,
  onOpenPersonalResume,
  onOpenEvidenceProfile,
  onRefresh,
  onLlmEvaluate,
  llmEvaluatingKeys,
  resumeSuggestingKeys,
  interviewPreparingKeys,
  sortByLlmScore,
  setSortByLlmScore,
  onLoadJobDetail,
  onLoadReport,
  onLoadGreetingDraft,
  onSaveGreetingDraft,
  onPreflightGreeting,
  onPrepareGreeting,
  onGenerateResumeSuggestions,
  onLoadResumeSuggestion,
  onGenerateInterviewPrep,
  onLoadInterviewPrep,
  onUpdateStatus,
  onDeleteItem,
  onOpenResumeMaterials,
  targetSourceKey,
  targetRequirementId,
  targetRequestId,
  project = '',
  taskRunning = false,
  taskStatus,
  onAutoSendGreeting,
  onStartBatchAutoGreeting,
  onStopTask,
  onBatchDeleteItems,
  onPinItems,
  onBatchLlmEvaluate,
  onShowNotice,
}: {
  pipeline: PipelineResponse | null;
  evidenceOverview: EvidenceOverviewResponse | null;
  evidenceLoading: boolean;
  evidenceError: string;
  onClassifyEvidenceCoverage: (
    requirementId: string,
    classification: EvidenceClassification,
    evidenceIds?: string[],
    rationale?: string,
    confidence?: number,
  ) => Promise<EvidenceMutationResponse | null>;
  onCreateEvidenceItem: (item: EvidenceItemInput) => Promise<EvidenceMutationResponse | null>;
  onUpdateEvidenceItem: (item: EvidenceItem) => Promise<EvidenceMutationResponse | null>;
  onConfirmEvidenceItem: (evidenceId: string) => Promise<EvidenceMutationResponse | null>;
  onOpenPersonalResume: () => void;
  onOpenEvidenceProfile: () => void;
  onRefresh: () => void;
  onLlmEvaluate: (sourceKey: string) => void;
  llmEvaluatingKeys: string[];
  resumeSuggestingKeys: string[];
  interviewPreparingKeys: string[];
  sortByLlmScore: boolean;
  setSortByLlmScore: (value: boolean | ((current: boolean) => boolean)) => void;
  onLoadJobDetail: (project: string, jobId: number) => Promise<Job | null>;
  onLoadReport: (sourceKey: string) => Promise<PipelineReportResponse | null>;
  onLoadGreetingDraft: (sourceKey: string) => Promise<GreetingDraftResponse | null>;
  onSaveGreetingDraft: (sourceKey: string, editedText: string, status: GreetingDraftStatus) => Promise<GreetingDraftResponse | null>;
  onPreflightGreeting: (sourceKey: string, message: string) => Promise<GreetingPreflightResponse | null>;
  onPrepareGreeting: (sourceKey: string, message: string) => Promise<GreetingPrepareResponse | null>;
  onGenerateResumeSuggestions: (sourceKey: string) => Promise<ResumeSuggestionResponse | null>;
  onLoadResumeSuggestion: (sourceKey: string) => Promise<ResumeSuggestionResponse | null>;
  onGenerateInterviewPrep: (sourceKey: string, userNotes: string) => Promise<InterviewPrepResponse | null>;
  onLoadInterviewPrep: (sourceKey: string) => Promise<InterviewPrepResponse | null>;
  onUpdateStatus: (sourceKey: string, decisionStatus: string) => Promise<boolean>;
  onDeleteItem: (sourceKey: string) => Promise<boolean>;
  onOpenResumeMaterials: (target: ResumeNavigationTarget) => void;
  targetSourceKey?: string;
  targetRequirementId?: string;
  targetRequestId?: number;
  project?: string;
  taskRunning?: boolean;
  taskStatus?: Status;
  onAutoSendGreeting?: (body: GreetingAutoSendRequest) => Promise<unknown>;
  onStartBatchAutoGreeting?: (body: BatchAutoGreetingRequest) => Promise<BatchAutoGreetingResponse | null>;
  onStopTask?: () => void;
  onBatchDeleteItems?: (sourceKeys: string[]) => Promise<boolean>;
  onPinItems?: (sourceKeys: string[], pinned: boolean) => Promise<boolean>;
  onBatchLlmEvaluate?: (sourceKeys: string[]) => unknown;
  onShowNotice?: (message: string) => void;
}) {
  const { t } = useAppTranslation();

  const STATUS_OPTIONS: Array<{ value: DecisionStatus; label: string }> = useMemo(
    () => [
      { value: 'needs_llm', label: getDecisionLabel('needs_llm', t) },
      { value: 'needs_review', label: getDecisionLabel('needs_review', t) },
      { value: 'ready_to_greet', label: getDecisionLabel('ready_to_greet', t) },
      { value: 'greeted', label: getDecisionLabel('greeted', t) },
      { value: 'replied', label: getDecisionLabel('replied', t) },
      { value: 'resume_sent', label: getDecisionLabel('resume_sent', t) },
      { value: 'interviewing', label: getDecisionLabel('interviewing', t) },
      { value: 'skipped', label: getDecisionLabel('skipped', t) },
      { value: 'archived', label: getDecisionLabel('archived', t) },
    ],
    [t],
  );

  const STATUS_FILTERS: Array<{ value: 'all' | DecisionStatus; label: string }> = useMemo(
    () => [
      { value: 'all', label: t('jobs.allJobs') },
      ...STATUS_OPTIONS,
    ],
    [t, STATUS_OPTIONS],
  );

  const pending = pipeline?.pending || [];
  const processed = pipeline?.processed || [];
  const jobLabels = useMemo(
    () => new Map([...pending, ...processed].map((item) => [item.sourceKey, `${item.company} · ${item.title}`])),
    [pending, processed],
  );
  const [statusFilter, setStatusFilter] = useState<'all' | DecisionStatus>('all');
  const [commProgressFilter, setCommProgressFilter] = useState<'all' | 'uncontacted' | 'greeted_waiting' | 'advancing'>('all');
  const [evidenceFilter, setEvidenceFilter] = useState<'all' | EvidenceReadiness>('all');
  const [sortByEvidence, setSortByEvidence] = useState(false);
  const [timeSort, setTimeSort] = useState<'none' | 'added_desc' | 'added_asc'>('none');
  const [listCollapsed, setListCollapsed] = useState(false);
  const [batchGreetTargets, setBatchGreetTargets] = useState<PipelineItem[] | null>(null);
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set());
  const lastClickedIndexRef = useRef<number>(-1);
  const [contextMenu, setContextMenu] = useState<{ x: number; y: number; item: PipelineItem } | null>(null);
  const contextMenuRef = useRef<HTMLDivElement | null>(null);
  const [evidenceFocus, setEvidenceFocus] = useState<{ sourceKey: string; requestId: number } | null>(null);
  const evaluatingSet = new Set(llmEvaluatingKeys);
  const suggestingSet = new Set(resumeSuggestingKeys);
  const preparingSet = new Set(interviewPreparingKeys);
  const resetWorkspaceRef = useRef<() => void>(() => {});
  const initialSelectionAppliedRef = useRef(false);

  const resetWorkspace = useCallback(() => {
    resetWorkspaceRef.current();
  }, []);
  const revealTargetInAllStatuses = useCallback(() => {
    setStatusFilter('all');
  }, []);

  const {
    selectedSourceKey,
    selectedItem,
    selectedJob,
    detailLoading,
    selectItem,
    clearSelection,
  } = useSelectedPipelineItem({
    pending,
    onLoadJobDetail,
    onSelectionReset: resetWorkspace,
    onTargetSelected: revealTargetInAllStatuses,
    targetSourceKey,
    targetRequestId,
  });

  const {
    report,
    resumeSuggestion,
    interviewPrep,
    reportLoading,
    resumeLoading,
    interviewLoading,
    viewReport,
    closeReport,
    viewResumeSuggestion,
    closeResumeSuggestion,
    generateResumeSuggestion,
    viewInterviewPrep,
    closeInterviewPrep,
    generateInterviewPrep,
    clearArtifacts,
  } = useJobWorkspaceArtifacts({
    selectedItem,
    onLoadReport,
    onGenerateResumeSuggestions,
    onLoadResumeSuggestion,
    onGenerateInterviewPrep,
    onLoadInterviewPrep,
  });

  const {
    greetingDraft,
    greetingLoading,
    greetingSaving,
    greetingPreparing,
    saveGreetingDraft,
    preflightGreeting,
    prepareGreeting,
    reloadGreetingDraft,
    clearGreetingDraft,
  } = useGreetingDraftEditor({
    selectedItem,
    onLoadGreetingDraft,
    onSaveGreetingDraft,
    onPreflightGreeting,
    onPrepareGreeting,
  });

  const prevTaskStatusRef = useRef<Status | undefined>(taskStatus);
  useEffect(() => {
    const prev = prevTaskStatusRef.current;
    prevTaskStatusRef.current = taskStatus;
    if (prev === 'auto-greeting' && taskStatus !== 'auto-greeting') {
      void reloadGreetingDraft();
    }
  }, [reloadGreetingDraft, taskStatus]);

  useEffect(() => {
    if (report?.healedFromJson) {
      void reloadGreetingDraft();
    }
  }, [reloadGreetingDraft, report?.healedFromJson]);

  resetWorkspaceRef.current = () => {
    clearArtifacts();
    clearGreetingDraft();
  };

  const isSelectedResumeSuggesting = selectedItem ? suggestingSet.has(selectedItem.sourceKey) : false;
  const isSelectedInterviewPreparing = selectedItem ? preparingSet.has(selectedItem.sourceKey) : false;
  const isSelectedLlmEvaluating = selectedItem ? (evaluatingSet.has(selectedItem.sourceKey) || Boolean(selectedItem.autoEvaluating)) : false;

  const requirementsBySourceKey = useMemo(() => {
    const grouped = new Map<string, EvidenceRequirement[]>();
    (evidenceOverview?.requirements || []).forEach((requirement) => {
      if (requirement.active === false) return;
      const requirements = grouped.get(requirement.sourceKey) || [];
      requirements.push(requirement);
      grouped.set(requirement.sourceKey, requirements);
    });
    return grouped;
  }, [evidenceOverview?.requirements]);
  const coverageByRequirement = useMemo(
    () => new Map((evidenceOverview?.coverages || []).map((coverage) => [coverage.requirementId, coverage])),
    [evidenceOverview?.coverages],
  );
  const evidenceReadinessBySourceKey = useMemo(
    () => new Map(pending.map((item) => [
      item.sourceKey,
      getEvidenceReadiness(item, requirementsBySourceKey.get(item.sourceKey) || [], coverageByRequirement),
    ])),
    [coverageByRequirement, pending, requirementsBySourceKey],
  );

  const isItemCommunicated = useCallback((item: PipelineItem) => (
    Boolean(item.communicated || ['greeted', 'replied', 'resume_sent', 'interviewing'].includes(item.decisionStatus))
  ), []);

  const parsePipelineTimestamp = useCallback((item: PipelineItem) => {
    const raw = item.firstSeen || item.lastSeen || item.addedAt || '';
    if (!raw) return 0;
    const normalized = raw.includes('T') ? raw : raw.replace(' ', 'T');
    const ms = Date.parse(normalized);
    return Number.isFinite(ms) ? ms : 0;
  }, []);

  const parseAddedTimestamp = useCallback((item: PipelineItem) => {
    const raw = item.addedAt || item.lastSeen || item.firstSeen || '';
    if (!raw) return 0;
    const normalized = raw.includes('T') ? raw : raw.replace(' ', 'T');
    const ms = Date.parse(normalized);
    return Number.isFinite(ms) ? ms : 0;
  }, []);

  const compactTimeText = useCallback((item: PipelineItem) => {
    const raw = item.firstSeen || item.addedAt || item.lastSeen || '';
    const m = raw.match(/^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/);
    if (!m) return raw;
    return m[4] && m[5] ? `${m[2]}-${m[3]} ${m[4]}:${m[5]}` : `${m[2]}-${m[3]}`;
  }, []);

  const displayedPending = useMemo(() => {
    const statusFiltered = statusFilter === 'all'
      ? pending
      : pending.filter((item) => item.decisionStatus === statusFilter);
    const commFiltered = commProgressFilter === 'all'
      ? statusFiltered
      : statusFiltered.filter((item) => {
          const comm = isItemCommunicated(item);
          if (commProgressFilter === 'uncontacted') return !comm;
          if (commProgressFilter === 'greeted_waiting') return item.decisionStatus === 'greeted' || (comm && !['replied', 'resume_sent', 'interviewing'].includes(item.decisionStatus));
          return ['replied', 'resume_sent', 'interviewing'].includes(item.decisionStatus);
        });
    const filtered = evidenceFilter === 'all'
      ? commFiltered
      : commFiltered.filter((item) => evidenceReadinessBySourceKey.get(item.sourceKey)?.status === evidenceFilter);

    const hasPinned = filtered.some((item) => item.pinned);
    if (!hasPinned && !sortByLlmScore && !sortByEvidence && timeSort === 'none') return filtered;

    return [...filtered].sort((left, right) => {
      // Pinned items always float to the top
      const pinDiff = Number(Boolean(right.pinned)) - Number(Boolean(left.pinned));
      if (pinDiff) return pinDiff;
      if (left.pinned && right.pinned) {
        const leftPinAt = left.pinnedAt ? Date.parse(left.pinnedAt.replace(' ', 'T')) : 0;
        const rightPinAt = right.pinnedAt ? Date.parse(right.pinnedAt.replace(' ', 'T')) : 0;
        if (rightPinAt !== leftPinAt) return rightPinAt - leftPinAt;
      }
      if (timeSort === 'added_desc') {
        const diff = (parsePipelineTimestamp(right) || parseAddedTimestamp(right)) - (parsePipelineTimestamp(left) || parseAddedTimestamp(left));
        if (diff) return diff;
        const addedDiff = parseAddedTimestamp(right) - parseAddedTimestamp(left);
        if (addedDiff) return addedDiff;
        return (right.jobId ?? 0) - (left.jobId ?? 0);
      }
      if (timeSort === 'added_asc') {
        const diff = (parsePipelineTimestamp(left) || parseAddedTimestamp(left)) - (parsePipelineTimestamp(right) || parseAddedTimestamp(right));
        if (diff) return diff;
        const addedDiff = parseAddedTimestamp(left) - parseAddedTimestamp(right);
        if (addedDiff) return addedDiff;
        return (left.jobId ?? 0) - (right.jobId ?? 0);
      }
      if (sortByEvidence) {
        const readinessDifference = EVIDENCE_READINESS_ORDER[evidenceReadinessBySourceKey.get(left.sourceKey)?.status || 'unassessed']
          - EVIDENCE_READINESS_ORDER[evidenceReadinessBySourceKey.get(right.sourceKey)?.status || 'unassessed'];
        if (readinessDifference) return readinessDifference;
        const pendingDifference = (evidenceReadinessBySourceKey.get(right.sourceKey)?.pendingDecisionCount || 0)
          - (evidenceReadinessBySourceKey.get(left.sourceKey)?.pendingDecisionCount || 0);
        if (pendingDifference) return pendingDifference;
      }
      if (sortByLlmScore) return (right.llmScore ?? -1) - (left.llmScore ?? -1);
      return 0;
    });
  }, [commProgressFilter, evidenceFilter, evidenceReadinessBySourceKey, isItemCommunicated, parseAddedTimestamp, parsePipelineTimestamp, pending, sortByEvidence, sortByLlmScore, statusFilter, timeSort]);

  useEffect(() => {
    const valid = new Set(pending.map((item) => item.sourceKey));
    setSelectedKeys((prev) => {
      const next = new Set([...prev].filter((k) => valid.has(k)));
      return next.size === prev.size ? prev : next;
    });
  }, [pending]);

  useEffect(() => {
    if (!contextMenu) return undefined;
    const onPointerDown = (e: MouseEvent) => {
      if (contextMenuRef.current?.contains(e.target as Node)) return;
      setContextMenu(null);
    };
    const close = () => setContextMenu(null);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setContextMenu(null);
    };
    window.addEventListener('mousedown', onPointerDown, true);
    window.addEventListener('keydown', onKey);
    window.addEventListener('scroll', close, true);
    return () => {
      window.removeEventListener('mousedown', onPointerDown, true);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('scroll', close, true);
    };
  }, [contextMenu]);

  const batchCandidates = useMemo<BatchGreetingCandidate[]>(
    () => (batchGreetTargets || []).map((item) => ({
      key: item.sourceKey,
      jobId: item.jobId,
      sourceKey: item.sourceKey,
      title: item.title,
      company: item.company,
      communicated: isItemCommunicated(item),
      isClosed: item.liveStatus === 'closed',
      hasCustomDraft: Boolean(item.reportPath),
      score: item.llmScore ?? item.score ?? null,
      hasValidUrl: Boolean(item.url && item.url.includes('zhipin.com/job_detail/')),
    })),
    [batchGreetTargets, isItemCommunicated],
  );

  const selectedPendingItems = useMemo(
    () => displayedPending.filter((item) => selectedKeys.has(item.sourceKey)),
    [displayedPending, selectedKeys],
  );
  const allDisplayedSelected = displayedPending.length > 0 && displayedPending.every((item) => selectedKeys.has(item.sourceKey));

  const toggleCardSelection = (item: PipelineItem, index: number, shiftKey = false) => {
    setSelectedKeys((prev) => {
      const next = new Set(prev);
      const shouldSelect = !next.has(item.sourceKey);
      if (shiftKey && lastClickedIndexRef.current >= 0 && lastClickedIndexRef.current < displayedPending.length) {
        const lo = Math.min(lastClickedIndexRef.current, index);
        const hi = Math.max(lastClickedIndexRef.current, index);
        for (let i = lo; i <= hi; i += 1) {
          const k = displayedPending[i]?.sourceKey;
          if (!k) continue;
          if (shouldSelect) next.add(k);
          else next.delete(k);
        }
      } else if (shouldSelect) {
        next.add(item.sourceKey);
      } else {
        next.delete(item.sourceKey);
      }
      lastClickedIndexRef.current = index;
      return next;
    });
  };

  const toggleSelectAllDisplayed = () => {
    setSelectedKeys((prev) => {
      const next = new Set(prev);
      if (allDisplayedSelected) {
        displayedPending.forEach((it) => next.delete(it.sourceKey));
      } else {
        displayedPending.forEach((it) => next.add(it.sourceKey));
      }
      return next;
    });
  };

  const openBatchGreetingWithCheck = (targets: PipelineItem[]) => {
    if (taskRunning) {
      const msg = describeBusyBrowserTask(taskStatus);
      if (onShowNotice) onShowNotice(msg);
      else window.alert(msg);
      return;
    }
    setBatchGreetTargets(targets);
  };

  const handleBatchDelete = async (keys: string[]) => {
    if (!keys.length) return;
    const msg = keys.length === 1
      ? t('pipeline.confirmDelete')
      : `确定删除已选中的 ${keys.length} 个候选岗位及其生成的报告/简历材料吗？`;
    if (!window.confirm(msg)) return;
    let ok = false;
    if (keys.length > 1 && onBatchDeleteItems) {
      ok = await onBatchDeleteItems(keys);
    } else if (onBatchDeleteItems) {
      ok = await onBatchDeleteItems(keys);
    } else {
      for (const k of keys) {
        ok = (await onDeleteItem(k)) || ok;
      }
    }
    if (ok) {
      setSelectedKeys((prev) => {
        const next = new Set(prev);
        keys.forEach((k) => next.delete(k));
        return next;
      });
      if (selectedItem && keys.includes(selectedItem.sourceKey)) {
        clearSelection();
      }
    }
  };

  const handlePinToggle = async (keys: string[], pinned: boolean) => {
    if (!keys.length || !onPinItems) return;
    await onPinItems(keys, pinned);
  };

  const openEvidenceReadiness = useCallback((item: PipelineItem) => {
    setEvidenceFocus((current) => ({
      sourceKey: item.sourceKey,
      requestId: (current?.requestId || 0) + 1,
    }));
    void selectItem(item);
  }, [selectItem]);

  useEffect(() => {
    if (initialSelectionAppliedRef.current || selectedSourceKey || !displayedPending.length) return;
    if (targetSourceKey && targetRequestId) return;
    initialSelectionAppliedRef.current = true;
    void selectItem(displayedPending[0]);
  }, [displayedPending, selectItem, selectedSourceKey, targetRequestId, targetSourceKey]);

  const riskText = (risk?: string) => {
    if (risk === 'matched') return t('pipeline.risk.ok');
    if (risk === 'near') return t('pipeline.risk.near');
    if (risk === 'risk') return t('pipeline.risk.risk');
    return t('pipeline.risk.unknown');
  };

  const changeStatus = async (sourceKey: string, decisionStatus: DecisionStatus) => {
    await onUpdateStatus(sourceKey, decisionStatus);
  };

  type PipelineSortMode = 'default' | 'added_desc' | 'added_asc' | 'llm' | 'evidence';
  const sortMode: PipelineSortMode = timeSort !== 'none'
    ? timeSort
    : sortByEvidence
      ? 'evidence'
      : sortByLlmScore
        ? 'llm'
        : 'default';
  const changeSortMode = (mode: PipelineSortMode) => {
    setTimeSort(mode === 'added_desc' || mode === 'added_asc' ? mode : 'none');
    setSortByEvidence(mode === 'evidence');
    setSortByLlmScore(mode === 'llm');
  };

  const deleteSelected = async () => {
    if (!selectedItem) return;
    const ok = window.confirm(t('pipeline.confirmDelete'));
    if (!ok) return;
    if (await onDeleteItem(selectedItem.sourceKey)) {
      clearSelection();
    }
  };

  return (
    <div className="pipeline-page h-full flex flex-col">
      <div className="pipeline-commandbar">
        <div className="pipeline-commandbar__heading">
          <h2 className="text-lg font-semibold text-zinc-100">{t('pipeline.title')}</h2>
          <p className="text-xs text-zinc-500">
            {t('pipeline.pending', { n: pending.length.toLocaleString() })} / {t('pipeline.processed', { n: processed.length.toLocaleString() })}
          </p>
        </div>
        <div className="pipeline-commandbar__controls">
          <label className="pipeline-select-control">
            <span>沟通</span>
            <select value={commProgressFilter} onChange={(event) => setCommProgressFilter(event.target.value as 'all' | 'uncontacted' | 'greeted_waiting' | 'advancing')}>
              <option value="all">全部进度 · {pending.length}</option>
              <option value="uncontacted">未沟通 · {pending.filter((it) => !isItemCommunicated(it)).length}</option>
              <option value="greeted_waiting">已打招呼(待回复) · {pending.filter((it) => it.decisionStatus === 'greeted').length}</option>
              <option value="advancing">HR已回复/推进中 · {pending.filter((it) => ['replied', 'resume_sent', 'interviewing'].includes(it.decisionStatus)).length}</option>
            </select>
          </label>
          <label className="pipeline-select-control">
            <span>{t('pipeline.status')}</span>
            <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as 'all' | DecisionStatus)}>
              {STATUS_FILTERS.map((filter) => (
                <option key={filter.value} value={filter.value}>
                  {filter.label} · {filter.value === 'all' ? pending.length : pending.filter((item) => item.decisionStatus === filter.value).length}
                </option>
              ))}
            </select>
          </label>
          <label className="pipeline-select-control">
            <span>{t('pipeline.evidence.title')}</span>
            <select value={evidenceFilter} onChange={(event) => setEvidenceFilter(event.target.value as 'all' | EvidenceReadiness)}>
              {(['all', 'ready', 'needs_confirmation', 'hard_gap', 'unassessed'] as const).map((filter) => (
                <option key={filter} value={filter}>
                  {t(`pipeline.evidence.filters.${filter}`)} · {filter === 'all' ? pending.length : pending.filter((item) => evidenceReadinessBySourceKey.get(item.sourceKey)?.status === filter).length}
                </option>
              ))}
            </select>
          </label>
          <label className="pipeline-select-control pipeline-select-control--sort">
            <ArrowDownWideNarrow size={14} />
            <select value={sortMode} onChange={(event) => changeSortMode(event.target.value as PipelineSortMode)} disabled={!pending.length} aria-label={t('pipeline.sortLabel')}>
              <option value="default">{t('pipeline.sortDefault')}</option>
              <option value="added_desc">按入库时间：最新优先</option>
              <option value="added_asc">按入库时间：最早优先</option>
              <option value="llm">{t('pipeline.llmSort')}</option>
              <option value="evidence">{t('pipeline.evidence.sort')}</option>
            </select>
          </label>
          {onStartBatchAutoGreeting && (
            <button
              type="button"
              onClick={() => openBatchGreetingWithCheck(selectedPendingItems.length > 0 ? selectedPendingItems : displayedPending)}
              disabled={!displayedPending.length}
              className={`inline-flex items-center gap-1.5 rounded px-3 py-1.5 text-xs font-medium text-white transition-colors disabled:opacity-45 ${taskRunning ? 'bg-emerald-600/80 hover:bg-emerald-600' : 'bg-emerald-600 hover:bg-emerald-500'}`}
              title={taskRunning ? describeBusyBrowserTask(taskStatus) : '对已选岗位（未勾选时按当前筛选候选列表）批量自动打招呼'}
            >
              <Send size={13} />
              <span>{selectedPendingItems.length > 0 ? `批量打招呼 (${selectedPendingItems.length})` : '批量打招呼'}</span>
            </button>
          )}
          <button aria-label={t('pipeline.refresh')} title={t('pipeline.refresh')} onClick={onRefresh} className="pipeline-toolbar-button p-1.5 border rounded transition-colors">
            <RefreshCw size={14} />
          </button>
        </div>
      </div>

      {taskRunning && taskStatus === 'auto-greeting' && (
        <div className="mb-2.5 flex items-center justify-between rounded border border-emerald-800/60 bg-emerald-950/25 px-3 py-1.5 text-xs text-emerald-300">
          <div className="flex items-center gap-2">
            <Loader2 size={13} className="animate-spin text-emerald-400" />
            <span>自动打招呼执行中 · 已有精评话术的岗位自动发送定制对位话术，未精评岗位触发 BOSS 默认招呼语</span>
          </div>
          {onStopTask && (
            <button
              type="button"
              onClick={onStopTask}
              className="rounded border border-amber-800/70 bg-amber-950/40 px-2 py-0.5 text-[11px] font-medium text-amber-300 hover:bg-amber-950/60"
            >
              停止任务
            </button>
          )}
        </div>
      )}

      <div className="pipeline-workspace relative flex min-h-0 flex-1 overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950/40">
          <aside className={`pipeline-list ${selectedItem ? 'hidden min-[900px]:flex' : 'flex'} ${listCollapsed && selectedItem ? 'pipeline-list--collapsed' : ''} w-full shrink-0 flex-col border-r border-zinc-800 bg-zinc-950/70 min-[900px]:w-[19rem] lg:w-[20rem] xl:w-[22rem]`}>
          <div className="flex items-center justify-between border-b border-zinc-800 px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={toggleSelectAllDisplayed}
                disabled={!displayedPending.length}
                className="inline-flex items-center justify-center rounded p-1 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100 disabled:opacity-40"
                title={allDisplayedSelected ? '取消全选当前列表' : '全选当前筛选候选（支持右键菜单与 Shift 连选）'}
              >
                {allDisplayedSelected ? <CheckSquare size={15} className="text-indigo-400" /> : <Square size={15} />}
              </button>
              <div>
                <div className="text-sm font-semibold text-zinc-100">{t('pipeline.title')}</div>
                <div className="mt-0.5 text-[11px] text-zinc-500">
                  {t('pipeline.pending', { n: displayedPending.length.toLocaleString() })} · 右键卡片可置顶/删除
                </div>
              </div>
            </div>
            {sortMode !== 'default' && (
              <span className="pipeline-status pipeline-status--success rounded border px-2 py-1 text-[10px] font-medium">
                {sortMode === 'added_desc'
                  ? '最新入库'
                  : sortMode === 'added_asc'
                    ? '最早入库'
                    : sortMode === 'llm'
                      ? t('pipeline.llmSort')
                      : t('pipeline.evidence.sort')}
              </span>
            )}
          </div>
          {selectedKeys.size > 0 && (
            <div className="flex flex-wrap items-center justify-between gap-1.5 border-b border-indigo-800/50 bg-indigo-950/25 px-3 py-2 text-[11px]">
              <span className="font-medium text-indigo-200">已选 {selectedKeys.size} 项</span>
              <div className="flex flex-wrap items-center gap-1">
                {onPinItems && (
                  <button
                    type="button"
                    onClick={() => {
                      const allPinned = selectedPendingItems.length > 0 && selectedPendingItems.every((it) => it.pinned);
                      void handlePinToggle([...selectedKeys], !allPinned);
                    }}
                    className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-zinc-200 hover:bg-zinc-800"
                    title="置顶或取消置顶已选岗位"
                  >
                    <Pin size={11} />
                    <span>{selectedPendingItems.length > 0 && selectedPendingItems.every((it) => it.pinned) ? '取消置顶' : '置顶'}</span>
                  </button>
                )}
                {onBatchLlmEvaluate && (
                  <button
                    type="button"
                    onClick={() => onBatchLlmEvaluate([...selectedKeys])}
                    className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-zinc-200 hover:bg-zinc-800"
                    title="对已选候选岗位批量执行精评"
                  >
                    <BrainCircuit size={11} />
                    <span>精评</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => { void handleBatchDelete([...selectedKeys]); }}
                  className="inline-flex items-center gap-1 rounded border border-red-900/70 bg-red-950/35 px-2 py-1 text-red-300 hover:bg-red-950/55"
                  title="批量删除已选候选岗位及关联报告"
                >
                  <Trash2 size={11} />
                  <span>删除</span>
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedKeys(new Set())}
                  className="rounded px-1.5 py-1 text-zinc-400 hover:text-zinc-200"
                >
                  清空
                </button>
              </div>
            </div>
          )}
          <div className="min-h-0 flex-1 overflow-y-auto p-2">
          {displayedPending.length ? (
            <div className="space-y-2">
              {displayedPending.map((item, index) => {
                const isLlmEvaluating = evaluatingSet.has(item.sourceKey) || Boolean(item.autoEvaluating);
                const materialReadyCount = [item.reportPath, item.resumeSuggestionPath, item.resumeDraftPath, item.interviewPrepPath].filter(Boolean).length;
                const isSelected = selectedSourceKey === item.sourceKey;
                const isChecked = selectedKeys.has(item.sourceKey);
                const isClosed = item.liveStatus === 'closed';
                const timeLabel = compactTimeText(item);
                return (
                  <div
                      key={item.sourceKey || item.raw}
                      role="button"
                      tabIndex={0}
                      onContextMenu={(event) => {
                        event.preventDefault();
                        const x = Math.min(event.clientX, window.innerWidth - 220);
                        const y = Math.min(event.clientY, window.innerHeight - 230);
                        setContextMenu({ x, y, item });
                      }}
                      onClick={(event) => {
                        if ((event.target as HTMLElement).closest('[data-card-checkbox]')) {
                          return;
                        }
                        if (event.ctrlKey || event.metaKey) {
                          toggleCardSelection(item, index, event.shiftKey);
                          return;
                        }
                        if (event.shiftKey && selectedKeys.size > 0) {
                          toggleCardSelection(item, index, true);
                          return;
                        }
                        if ((event.target as HTMLElement).closest('[data-evidence-readiness]')) {
                          openEvidenceReadiness(item);
                          return;
                        }
                        lastClickedIndexRef.current = index;
                        void selectItem(item);
                      }}
                      onKeyDown={(event) => {
                        if (event.key === 'Enter' || event.key === ' ') {
                          event.preventDefault();
                          void selectItem(item);
                        }
                      }}
                      aria-pressed={isSelected}
                      className={`pipeline-job-card cursor-pointer w-full rounded-md border p-3 text-left transition-colors ${isSelected ? 'pipeline-job-card--selected' : isLlmEvaluating ? 'pipeline-job-card--evaluating' : ''} ${isChecked ? 'ring-1 ring-indigo-500/60' : ''}`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex min-w-0 items-start gap-2">
                        <button
                          type="button"
                          data-card-checkbox
                          onClick={(e) => {
                            e.stopPropagation();
                            toggleCardSelection(item, index, e.shiftKey);
                          }}
                          className="mt-0.5 shrink-0 text-zinc-500 hover:text-indigo-300"
                          aria-label={isChecked ? '取消勾选该岗位' : '勾选该岗位（支持 Shift 连选）'}
                          title="勾选多选（按住 Shift 点击可连选区间）"
                        >
                          {isChecked ? <CheckSquare size={14} className="text-indigo-400" /> : <Square size={14} />}
                        </button>
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            {item.pinned && (
                              <span className="inline-flex shrink-0 items-center gap-0.5 rounded border border-amber-800/70 bg-amber-950/35 px-1.5 py-0.2 text-[10px] font-medium text-amber-300" title="已置顶">
                                <Pin size={10} />置顶
                              </span>
                            )}
                            {isClosed && (
                              <span className="inline-flex shrink-0 items-center rounded border border-red-800/70 bg-red-950/40 px-1.5 py-0.2 text-[10px] font-medium text-red-300" title="该岗位已停止招聘或关闭">
                                已关闭
                              </span>
                            )}
                            <div className="truncate text-sm font-semibold text-zinc-100" title={item.title}>{item.title}</div>
                          </div>
                          <div className="mt-1 flex items-center gap-1.5 text-xs text-zinc-400">
                            {item.isOfficial && (
                              <span className="shrink-0 rounded border border-sky-800/70 bg-sky-950/35 px-1.5 py-0.2 text-[10px] font-medium text-sky-300">
                                {item.sourceLabel || '官网'}
                              </span>
                            )}
                            <span className="truncate" title={item.company}>{item.company}</span>
                          </div>
                        </div>
                      </div>
                      <span className={`shrink-0 rounded border px-2 py-1 text-[10px] ${statusBadgeClass(item.decisionStatus)}`}>
                        {getDecisionLabel(item.decisionStatus, t)}
                      </span>
                    </div>

                    <div className="mt-2 flex min-w-0 items-center gap-2 text-[11px] text-zinc-500">
                      <span className="truncate">{item.city || '-'}</span>
                      <span className="text-zinc-700">/</span>
                      <span className="shrink-0 font-medium text-emerald-400">{item.salary || '-'}</span>
                      {timeLabel && (
                        <span className="ml-auto shrink-0 font-mono text-[10px] text-zinc-500" title={`入库：${item.firstSeen || '-'} | 加入候选：${item.addedAt || '-'}`}>
                          {timeLabel}
                        </span>
                      )}
                    </div>

                    <div className="mt-3 flex items-center gap-2">
                      <span className="pipeline-score-badge rounded px-2 py-1 text-[11px] font-medium">
                        {t('pipeline.score')} {item.score != null ? item.score.toFixed(1) : '-'}
                      </span>
                      <span className={`pipeline-llm-badge ${item.llmScore != null ? 'is-ready' : 'is-missing'} rounded px-2 py-1 text-[11px] font-medium`}>
                        {isLlmEvaluating ? <Loader2 size={11} className="mr-1 inline animate-spin" /> : null}
                        {t('pipeline.llm')} {item.llmScore != null ? item.llmScore.toFixed(1) : '-'}
                      </span>
                      {isItemCommunicated(item) && (
                        <span
                          className="inline-flex items-center gap-1 rounded border border-emerald-800/60 bg-emerald-950/30 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300"
                          title={item.greetedAt ? `沟通时间：${item.greetedAt}` : '已向该岗位发起沟通'}
                        >
                          <MessageSquareText size={10} />
                          <span>{item.greetingMethod === 'platform_default' ? '默认已聊' : '已沟通'}</span>
                        </span>
                      )}
                      <span className="ml-auto text-[10px] text-zinc-500">{materialReadyCount}/4 {t('pipeline.materials')}</span>
                    </div>

                    {(() => {
                      const readiness = evidenceReadinessBySourceKey.get(item.sourceKey) || getEvidenceReadiness(item, [], coverageByRequirement);
                      return (
                        <span
                          data-evidence-readiness
                          className={`mt-2 flex w-full items-center justify-between gap-2 rounded border px-2 py-1.5 text-left text-[10px] transition-colors ${evidenceReadinessClass(readiness.status)}`}
                          title={t('pipeline.evidence.openEvaluation')}
                        >
                          <span className="shrink-0 font-medium">{t(`pipeline.evidence.readiness.${readiness.status}`)}</span>
                          {readiness.requirementCount ? (
                            <span className="min-w-0 truncate text-right">
                              {readiness.supportedCount}/{readiness.requirementCount} {t('pipeline.evidence.covered')}
                              {' · '}{readiness.pendingDecisionCount} {t('pipeline.evidence.pending')}
                              {' · '}{readiness.confirmedHardGapCount} {t('pipeline.evidence.hardGaps')}
                            </span>
                          ) : (
                            <span>{t('pipeline.evidence.openEvaluation')}</span>
                          )}
                        </span>
                      );
                    })()}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="h-full flex items-center justify-center text-sm text-zinc-500">
              {t('pipeline.noMatch')}
            </div>
          )}
          </div>
        </aside>

        {selectedItem && (
          <div className={`pipeline-list-divider${listCollapsed ? ' pipeline-list-divider--collapsed' : ''}`}>
            <button
              type="button"
              className="pipeline-list-toggle"
              onClick={() => setListCollapsed((value) => !value)}
              aria-label={listCollapsed ? t('pipeline.showList') : t('pipeline.hideList')}
              title={listCollapsed ? t('pipeline.showList') : t('pipeline.hideList')}
            >
              {listCollapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}
            </button>
          </div>
        )}

        {selectedItem && (
          <JobWorkspace
            item={selectedItem}
            evidenceOverview={evidenceOverview}
            evidenceLoading={evidenceLoading}
            evidenceError={evidenceError}
            onClassifyEvidenceCoverage={onClassifyEvidenceCoverage}
            onCreateEvidenceItem={onCreateEvidenceItem}
            onUpdateEvidenceItem={onUpdateEvidenceItem}
            onConfirmEvidenceItem={onConfirmEvidenceItem}
            onOpenPersonalResume={onOpenPersonalResume}
            onOpenEvidenceProfile={onOpenEvidenceProfile}
            targetRequirementId={targetRequirementId}
            targetRequestId={targetRequestId}
            evidenceFocusRequestId={evidenceFocus?.sourceKey === selectedItem.sourceKey ? evidenceFocus.requestId : undefined}
            job={selectedJob}
            detailLoading={detailLoading}
            statusOptions={STATUS_OPTIONS}
            onClose={clearSelection}
            onStatusChange={(status) => { void changeStatus(selectedItem.sourceKey, status); }}
            onDelete={deleteSelected}
            onLlmEvaluate={() => onLlmEvaluate(selectedItem.sourceKey)}
            isLlmEvaluating={isSelectedLlmEvaluating}
            onViewReport={viewReport}
            reportLoading={reportLoading}
            greetingDraft={greetingDraft}
            greetingLoading={greetingLoading}
            greetingSaving={greetingSaving}
            greetingPreparing={greetingPreparing}
            onSaveGreetingDraft={saveGreetingDraft}
            onPreflightGreeting={preflightGreeting}
            onPrepareGreeting={prepareGreeting}
            onAutoSendGreeting={
              onAutoSendGreeting
                ? (message) => onAutoSendGreeting({
                    sourceKey: selectedItem.sourceKey,
                    message,
                    usePlatformDefaultIfEmpty: true,
                  })
                : undefined
            }
            taskRunning={taskRunning}
            taskStatus={taskStatus}
            onShowNotice={onShowNotice}
            onGenerateResumeSuggestions={generateResumeSuggestion}
            onViewResumeSuggestion={viewResumeSuggestion}
            isResumeSuggesting={isSelectedResumeSuggesting}
            resumeLoading={resumeLoading}
            onGenerateInterviewPrep={generateInterviewPrep}
            onViewInterviewPrep={viewInterviewPrep}
            isInterviewPreparing={isSelectedInterviewPreparing}
            interviewLoading={interviewLoading}
            onOpenResumeMaterials={() => onOpenResumeMaterials({
              sourceKey: selectedItem.sourceKey,
              jobId: selectedItem.jobId,
              company: selectedItem.company,
              title: selectedItem.title,
              city: selectedItem.city,
            })}
            jobLabels={jobLabels}
            layout="embedded"
          />
        )}
        {!selectedItem && (
          <div className="hidden min-w-0 flex-1 items-center justify-center bg-zinc-950/30 p-8 text-center lg:flex">
            <div className="max-w-sm">
              <BookOpenText className="mx-auto text-zinc-700" size={30} />
              <div className="mt-3 text-sm font-medium text-zinc-300">{t('resume.selectJob')}</div>
              <div className="mt-1 text-xs leading-relaxed text-zinc-600">{t('pipeline.noMatch')}</div>
            </div>
          </div>
        )}
      </div>

      {report && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 px-6 py-5"
          onClick={closeReport}
        >
          <div
            className="flex max-h-full w-full max-w-6xl flex-col overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4 border-b border-zinc-800 px-5 py-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <BookOpenText size={16} className="text-emerald-400" />
                  <h3 className="truncate text-base font-semibold text-zinc-100">{report.title || t('pipeline.report', { id: report.reportId })}</h3>
                  {report.healedFromJson && (
                    <span className="shrink-0 rounded border border-emerald-800/60 bg-emerald-950/30 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                      已从结构化记录自动恢复
                    </span>
                  )}
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                  {report.reportId && <span>{t('pipeline.report', { id: report.reportId })}</span>}
                  <span className="max-w-3xl truncate">{report.reportPath}</span>
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <button
                  onClick={() => {
                    const key = report.sourceKey;
                    closeReport();
                    onLlmEvaluate(key);
                  }}
                  disabled={evaluatingSet.has(report.sourceKey)}
                  className="inline-flex items-center gap-1.5 rounded border border-zinc-800 px-2.5 py-1.5 text-xs font-medium text-zinc-300 hover:bg-zinc-900 hover:text-zinc-100 disabled:opacity-50 transition-colors"
                >
                  <RefreshCw size={13} className={evaluatingSet.has(report.sourceKey) ? 'animate-spin' : ''} />
                  重新生成精评
                </button>
                <button
                  onClick={closeReport}
                  className="rounded border border-zinc-800 p-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100 transition-colors"
                >
                  <X size={16} />
                </button>
              </div>
            </div>
            <div className="overflow-auto px-8 py-6">
              {report.content && report.content.trim() ? (
                <article className="markdown-preview max-w-none text-sm leading-7">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>
                    {report.content}
                  </ReactMarkdown>
                </article>
              ) : (
                <div className="py-12 text-center text-sm text-zinc-500">
                  当前报告正文为空，可点击右上角「重新生成精评」重新生成完整报告。
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {resumeSuggestion && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 px-6 py-5"
          onClick={closeResumeSuggestion}
        >
          <div
            className="flex max-h-full w-full max-w-6xl flex-col overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4 border-b border-zinc-800 px-5 py-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <FileText size={16} className="text-indigo-400" />
                  <h3 className="truncate text-base font-semibold text-zinc-100">
                    {t('resume.suggestions', { id: resumeSuggestion.resumeSuggestionId })}
                  </h3>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                  <span className="max-w-3xl truncate">{resumeSuggestion.suggestionPath}</span>
                </div>
              </div>
              <button
                onClick={closeResumeSuggestion}
                className="rounded border border-zinc-800 p-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100 transition-colors"
              >
                <X size={16} />
              </button>
            </div>
            <div className="overflow-auto px-8 py-6">
              <article className="max-w-none text-sm leading-7 text-zinc-300 [&_h1]:mb-5 [&_h1]:text-2xl [&_h1]:font-semibold [&_h1]:text-zinc-100 [&_h2]:mb-3 [&_h2]:mt-8 [&_h2]:border-b [&_h2]:border-zinc-800 [&_h2]:pb-2 [&_h2]:text-lg [&_h2]:font-semibold [&_h2]:text-zinc-100 [&_h3]:mb-2 [&_h3]:mt-5 [&_h3]:font-semibold [&_h3]:text-zinc-100 [&_p]:my-3 [&_ul]:my-3 [&_ul]:list-disc [&_ul]:pl-6 [&_ol]:my-3 [&_ol]:list-decimal [&_ol]:pl-6 [&_li]:my-1 [&_strong]:text-zinc-100 [&_code]:rounded [&_code]:bg-zinc-900 [&_code]:px-1.5 [&_code]:py-0.5 [&_code]:text-indigo-300 [&_pre]:my-4 [&_pre]:overflow-auto [&_pre]:rounded [&_pre]:border [&_pre]:border-zinc-800 [&_pre]:bg-zinc-900 [&_pre]:p-4 [&_table]:my-4 [&_table]:w-full [&_table]:border-collapse [&_th]:border [&_th]:border-zinc-800 [&_th]:bg-zinc-900 [&_th]:px-3 [&_th]:py-2 [&_th]:text-left [&_th]:text-zinc-100 [&_td]:border [&_td]:border-zinc-800 [&_td]:px-3 [&_td]:py-2 [&_blockquote]:my-4 [&_blockquote]:border-l-2 [&_blockquote]:border-indigo-700 [&_blockquote]:pl-4 [&_blockquote]:text-zinc-400">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>
                  {resumeSuggestion.content}
                </ReactMarkdown>
              </article>
            </div>
          </div>
        </div>
      )}

      {interviewPrep && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 px-6 py-5"
          onClick={closeInterviewPrep}
        >
          <div
            className="flex max-h-full w-full max-w-6xl flex-col overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950 shadow-2xl"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-4 border-b border-zinc-800 px-5 py-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <BrainCircuit size={16} className="text-cyan-400" />
                  <h3 className="truncate text-base font-semibold text-zinc-100">
                    {t('pipeline.interviewPrepTitle', { id: interviewPrep.interviewPrepId })}
                  </h3>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
                  <span className="max-w-3xl truncate">{interviewPrep.prepPath}</span>
                </div>
              </div>
              <button
                onClick={closeInterviewPrep}
                className="rounded border border-zinc-800 p-1.5 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100 transition-colors"
              >
                <X size={16} />
              </button>
            </div>
            <div className="overflow-auto px-8 py-6">
              <article className="max-w-none text-sm leading-7 text-zinc-300 [&_h1]:mb-5 [&_h1]:text-2xl [&_h1]:font-semibold [&_h1]:text-zinc-100 [&_h2]:mb-3 [&_h2]:mt-8 [&_h2]:border-b [&_h2]:border-zinc-800 [&_h2]:pb-2 [&_h2]:text-lg [&_h2]:font-semibold [&_h2]:text-zinc-100 [&_h3]:mb-2 [&_h3]:mt-5 [&_h3]:font-semibold [&_h3]:text-zinc-100 [&_p]:my-3 [&_ul]:my-3 [&_ul]:list-disc [&_ul]:pl-6 [&_ol]:my-3 [&_ol]:list-decimal [&_ol]:pl-6 [&_li]:my-1 [&_strong]:text-zinc-100 [&_code]:rounded [&_code]:bg-zinc-900 [&_code]:px-1.5 [&_code]:py-0.5 [&_code]:text-cyan-300 [&_pre]:my-4 [&_pre]:overflow-auto [&_pre]:rounded [&_pre]:border [&_pre]:border-zinc-800 [&_pre]:bg-zinc-900 [&_pre]:p-4 [&_table]:my-4 [&_table]:w-full [&_table]:border-collapse [&_th]:border [&_th]:border-zinc-800 [&_th]:bg-zinc-900 [&_th]:px-3 [&_th]:py-2 [&_th]:text-left [&_th]:text-zinc-100 [&_td]:border [&_td]:border-zinc-800 [&_td]:px-3 [&_td]:py-2 [&_blockquote]:my-4 [&_blockquote]:border-l-2 [&_blockquote]:border-cyan-700 [&_blockquote]:pl-4 [&_blockquote]:text-zinc-400">
                <ReactMarkdown remarkPlugins={[remarkGfm]}>
                  {interviewPrep.content}
                </ReactMarkdown>
              </article>
            </div>
          </div>
        </div>
      )}
      {contextMenu && (() => {
        const targetIsInMulti = selectedKeys.has(contextMenu.item.sourceKey) && selectedKeys.size > 1;
        const targetKeys = targetIsInMulti ? [...selectedKeys] : [contextMenu.item.sourceKey];
        const targetItems = targetIsInMulti
          ? pending.filter((it) => selectedKeys.has(it.sourceKey))
          : [contextMenu.item];
        const allPinned = targetItems.every((it) => it.pinned);
        const suffix = targetKeys.length > 1 ? `（已选 ${targetKeys.length} 项）` : '';
        return (
          <div
            ref={contextMenuRef}
            role="menu"
            style={{ left: contextMenu.x, top: contextMenu.y }}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-[80] min-w-48 rounded-lg border border-zinc-700 bg-zinc-950 p-1.5 text-xs text-zinc-200 shadow-2xl"
          >
            {onPinItems && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setContextMenu(null);
                  void handlePinToggle(targetKeys, !allPinned);
                }}
                className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
              >
                {allPinned ? <PinOff size={13} className="text-amber-300" /> : <Pin size={13} className="text-amber-300" />}
                <span>{allPinned ? `取消置顶${suffix}` : `置顶岗位${suffix}`}</span>
              </button>
            )}
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                const idx = displayedPending.findIndex((it) => it.sourceKey === contextMenu.item.sourceKey);
                toggleCardSelection(contextMenu.item, Math.max(0, idx), false);
                setContextMenu(null);
              }}
              className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
            >
              <CheckSquare size={13} className="text-indigo-400" />
              <span>{selectedKeys.has(contextMenu.item.sourceKey) ? '取消勾选此项' : '勾选此项（多选）'}</span>
            </button>
            {onStartBatchAutoGreeting && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setContextMenu(null);
                  openBatchGreetingWithCheck(targetItems);
                }}
                className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
              >
                <Send size={13} className="text-emerald-400" />
                <span>自动打招呼{suffix}</span>
              </button>
            )}
            <button
              type="button"
              role="menuitem"
              onClick={() => {
                setContextMenu(null);
                if (targetKeys.length > 1 && onBatchLlmEvaluate) {
                  onBatchLlmEvaluate(targetKeys);
                } else {
                  onLlmEvaluate(contextMenu.item.sourceKey);
                }
              }}
              className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left hover:bg-zinc-900"
            >
              <BrainCircuit size={13} className="text-indigo-300" />
              <span>执行 LLM 精评{suffix}</span>
            </button>
            {contextMenu.item.url && (
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  const u = contextMenu.item.url;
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
                void handleBatchDelete(targetKeys);
              }}
              className="flex w-full items-center gap-2 rounded px-2.5 py-1.5 text-left text-red-300 hover:bg-red-950/40"
            >
              <Trash2 size={13} />
              <span>删除候选岗位{suffix}</span>
            </button>
          </div>
        );
      })()}
      {batchGreetTargets && onStartBatchAutoGreeting && (
        <BatchAutoGreetingDialog
          project={project || pending[0]?.project || ''}
          title="候选岗位批量自动打招呼"
          subtitle="对所选未沟通候选岗位逐个自动打招呼：已精评岗位发送定制对位话术，未精评岗位点击“立即沟通”发送 BOSS 默认招呼语。"
          candidates={batchCandidates}
          onClose={() => setBatchGreetTargets(null)}
          onStart={onStartBatchAutoGreeting}
        />
      )}
    </div>
  );
}
