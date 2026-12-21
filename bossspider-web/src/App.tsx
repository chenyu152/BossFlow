import { lazy, Suspense, type ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import { useAppTranslation } from './i18n';
import {
  AlertTriangle,
  Briefcase,
  BookOpenText,
  ChartNoAxesCombined,
  Code2,
  Crosshair,
  Cpu,
  Database,
  FileCheck2,
  FileText,
  Globe,
  Inbox,
  MessageSquareText,
  LayoutDashboard,
  ListPlus,
  Maximize2,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  PanelsTopLeft,
  Plus,
  Server,
  Sparkles,
  Square,
  Settings as SettingsIcon,
  Tags,
  Terminal,
  UserRound,
  X,
} from 'lucide-react';
import { StatusBadge } from './components/StatusBadge';
import { ThemePicker } from './components/ThemePicker';
import { GuidedTour } from './components/GuidedTour';
import { CitySelector } from './components/CitySelector';
import { useBossSpider } from './hooks/useBossSpider';
import { bossApi } from './api';
import { buildTemplateSeed, JOB_DIRECTION_TEMPLATES, type JobDirectionTemplate } from './jobTemplates';
import { chooseAccountProfileProject } from './projectSelection';
import type { DashboardTaskTarget } from './pages/Dashboard';
import type { AccountActivityDataChange, ResumeNavigationTarget, Tab } from './types';
import type { CommonErrorAlert } from './utils/commonErrors';

const Dashboard = lazy(() => import('./pages/Dashboard').then((module) => ({ default: module.Dashboard })));
const Evidence = lazy(() => import('./pages/Evidence').then((module) => ({ default: module.Evidence })));
const Interview = lazy(() => import('./pages/Interview').then((module) => ({ default: module.Interview })));
const MockInterview = lazy(() => import('./pages/MockInterview').then((module) => ({ default: module.MockInterview })));
const Jobs = lazy(() => import('./pages/Jobs').then((module) => ({ default: module.Jobs })));
const CareerSites = lazy(() => import('./pages/CareerSites').then((module) => ({ default: module.CareerSites })));
const AccountActivity = lazy(() => import('./pages/AccountActivity').then((module) => ({ default: module.AccountActivity })));
const Logs = lazy(() => import('./pages/Logs').then((module) => ({ default: module.Logs })));
const Pipeline = lazy(() => import('./pages/Pipeline').then((module) => ({ default: module.Pipeline })));
const PersonalResume = lazy(() => import('./pages/PersonalResume').then((module) => ({ default: module.PersonalResume })));
const Resume = lazy(() => import('./pages/Resume').then((module) => ({ default: module.Resume })));
const Rules = lazy(() => import('./pages/Rules').then((module) => ({ default: module.Rules })));
const Scope = lazy(() => import('./pages/Scope').then((module) => ({ default: module.Scope })));
const Settings = lazy(() => import('./pages/Settings').then((module) => ({ default: module.Settings })));
const Story = lazy(() => import('./pages/Story').then((module) => ({ default: module.Story })));

function PageLoading({ label }: { label: string }) {
  return (
    <div className="page-loading" role="status" aria-live="polite">
      <span className="page-loading__mark" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

function RailButton({
  icon,
  label,
  active,
  badge,
  badgeAlert,
  pulseDot,
  onClick,
}: {
  icon: ReactNode;
  label: string;
  active: boolean;
  badge?: number | string;
  badgeAlert?: boolean;
  pulseDot?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-current={active ? 'page' : undefined}
      className={`desktop-rail__button${active ? ' desktop-rail__button--active' : ''}`}
      title={label}
    >
      <span className="desktop-rail__icon">
        {icon}
        {pulseDot && (
          <span className="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-emerald-400 animate-pulse" />
        )}
      </span>
      <span className="desktop-rail__label">{label}</span>
      {badge !== undefined && badge !== 0 && badge !== '' && (
        <span className={`desktop-rail__badge${badgeAlert ? ' desktop-rail__badge--alert' : ''}`}>
          {typeof badge === 'number' && badge > 999 ? '999+' : badge}
        </span>
      )}
    </button>
  );
}

export default function App() {
  const { t, i18n } = useAppTranslation();
  const [activeTab, setActiveTab] = useState<Tab>('Dashboard');
  const [dbPathExpanded, setDbPathExpanded] = useState(false);
  const [selectedInterviewKey, setSelectedInterviewKey] = useState('');
  const [mockInterviewInitialView, setMockInterviewInitialView] = useState<'setup' | 'history'>('setup');
  const [selectedJobId, setSelectedJobId] = useState<number | null>(null);
  const [jobsSourcePreset, setJobsSourcePreset] = useState<string>('');
  const [selectedPipelineKey, setSelectedPipelineKey] = useState('');
  const [selectedEvidenceRequirementId, setSelectedEvidenceRequirementId] = useState('');
  const [selectedEvidenceTaskId, setSelectedEvidenceTaskId] = useState('');
  const [selectedResumeKey, setSelectedResumeKey] = useState('');
  const [selectedResumeTarget, setSelectedResumeTarget] = useState<ResumeNavigationTarget | null>(null);
  const [selectedStoryDraftId, setSelectedStoryDraftId] = useState('');
  const [dashboardTargetRequestId, setDashboardTargetRequestId] = useState(0);
  const [personalResumeDirty, setPersonalResumeDirty] = useState(false);
  const [createDirectionOpen, setCreateDirectionOpen] = useState(false);
  const [directionName, setDirectionName] = useState(JOB_DIRECTION_TEMPLATES[0].defaultName);
  const [directionCitiesText, setDirectionCitiesText] = useState('');
  const [selectedDirectionTemplateId, setSelectedDirectionTemplateId] = useState<string>(JOB_DIRECTION_TEMPLATES[0].id);
  const [directionCreateError, setDirectionCreateError] = useState('');
  const [creatingDirection, setCreatingDirection] = useState(false);
  const [scopeGuideAutoStartPending, setScopeGuideAutoStartPending] = useState(false);
  const [matchingGuideAutoStartPending, setMatchingGuideAutoStartPending] = useState(false);
  const [crawlGuideOpen, setCrawlGuideOpen] = useState(false);
  const [resumeGuideAutoStartPending, setResumeGuideAutoStartPending] = useState(false);
  const [resumeGuideAfterCrawl, setResumeGuideAfterCrawl] = useState(false);
  const [railCollapsed, setRailCollapsed] = useState(() => window.localStorage.getItem('bossflow.railCollapsed') === 'true');
  const [logsDrawerOpen, setLogsDrawerOpen] = useState(false);
  const [commonErrorAlert, setCommonErrorAlert] = useState<CommonErrorAlert | null>(null);
  const lastAlertRef = useRef<{ code: string; at: number }>({ code: '', at: 0 });
  const [accountActivityNewCount, setAccountActivityNewCount] = useState(0);
  const [dashboardRefreshToken, setDashboardRefreshToken] = useState(0);
  const previousActiveTabRef = useRef<Tab>('Dashboard');
  const accountActivityRefreshRequestRef = useRef(0);
  const [accountProfileProject, setAccountProfileProject] = useState(() => window.localStorage.getItem('bossflow.accountProfileProject') || '');
  const railRef = useRef<HTMLElement>(null);
  const boss = useBossSpider();
  const isWideWorkspace = activeTab === 'Jobs' || activeTab === 'CareerSites' || activeTab === 'AccountActivity' || activeTab === 'Pipeline' || activeTab === 'Evidence' || activeTab === 'PersonalResume' || activeTab === 'Resume' || activeTab === 'Story' || activeTab === 'Interview' || activeTab === 'MockInterview' || activeTab === 'Logs';
  const currentLanguage = i18n.resolvedLanguage || i18n.language;
  const hasUnsavedChanges = boss.isConfigDirty || personalResumeDirty;
  const activeProjectReady = !boss.loading
    && Boolean(boss.config?.project)
    && Boolean(boss.project)
    && boss.projects.includes(boss.project);
  const accountProfileReady = activeProjectReady && boss.projects.includes(accountProfileProject);

  useEffect(() => {
    if (!hasUnsavedChanges) return;
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', handleBeforeUnload);
    return () => window.removeEventListener('beforeunload', handleBeforeUnload);
  }, [hasUnsavedChanges]);

  useEffect(() => {
    window.localStorage.setItem('bossflow.railCollapsed', String(railCollapsed));
  }, [railCollapsed]);

  useEffect(() => {
    if (!logsDrawerOpen) return undefined;
    const onEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setLogsDrawerOpen(false);
    };
    document.addEventListener('keydown', onEscape);
    return () => document.removeEventListener('keydown', onEscape);
  }, [logsDrawerOpen]);

  useEffect(() => {
    if (!boss.loading && !boss.config && boss.projects.length === 0) {
      setCreateDirectionOpen(true);
    }
  }, [boss.config, boss.loading, boss.projects.length]);

  const confirmUnsavedConfig = useCallback(() => (
    !hasUnsavedChanges || window.confirm(t('notices.unsavedChangesLeaveConfirm'))
  ), [hasUnsavedChanges, t]);

  const confirmDiscardUnsavedConfig = useCallback(() => {
    if (!confirmUnsavedConfig()) return false;
    // This path is used for navigation only.  Restore the last saved values so
    // an abandoned draft neither triggers another warning nor gets saved later.
    if (boss.isConfigDirty) boss.discardConfigChanges();
    return true;
  }, [boss.discardConfigChanges, boss.isConfigDirty, confirmUnsavedConfig]);

  useEffect(() => {
    const openSettings = () => {
      if (!confirmDiscardUnsavedConfig()) return;
      setActiveTab('Settings');
    };
    window.addEventListener('bossflow:llm-settings-required', openSettings);
    return () => window.removeEventListener('bossflow:llm-settings-required', openSettings);
  }, [confirmDiscardUnsavedConfig]);

  const navigateToTab = useCallback((tab: Tab) => {
    if (tab === activeTab || confirmDiscardUnsavedConfig()) {
      setActiveTab(tab);
    }
  }, [activeTab, confirmDiscardUnsavedConfig]);

  useEffect(() => {
    const openAccountActivity = () => navigateToTab('AccountActivity');
    window.addEventListener('bossflow:open-account-activity', openAccountActivity);
    return () => window.removeEventListener('bossflow:open-account-activity', openAccountActivity);
  }, [navigateToTab]);

  useEffect(() => {
    const onCommonError = (event: Event) => {
      const detail = (event as CustomEvent<CommonErrorAlert>).detail;
      if (!detail) return;
      const now = Date.now();
      // Deduplicate identical alerts within 30s so concurrent background tasks do not spam dialogs
      if (lastAlertRef.current.code === detail.code && now - lastAlertRef.current.at < 30_000) {
        return;
      }
      lastAlertRef.current = { code: detail.code, at: now };
      setCommonErrorAlert(detail);
    };
    window.addEventListener('bossflow:common-error', onCommonError);
    return () => window.removeEventListener('bossflow:common-error', onCommonError);
  }, []);

  useEffect(() => {
    if (!activeProjectReady) return;
    const rememberedProfile = window.localStorage.getItem('bossflow.accountProfileProject') || '';
    const nextProfile = chooseAccountProfileProject(boss.projects, boss.project, rememberedProfile);
    if (accountProfileProject !== nextProfile) setAccountProfileProject(nextProfile);
    if (rememberedProfile !== nextProfile) window.localStorage.setItem('bossflow.accountProfileProject', nextProfile);
  }, [accountProfileProject, activeProjectReady, boss.project, boss.projects]);

  const refreshAccountActivityNewCount = useCallback(async () => {
    const requestId = ++accountActivityRefreshRequestRef.current;
    if (!activeProjectReady || !accountProfileReady) {
      setAccountActivityNewCount(0);
      return;
    }
    const project = boss.project;
    const profileProject = accountProfileProject;
    try {
      const result = await bossApi.getAccountActivity(project, 'all', 1, 1, '', true, {
        profileProject,
        importStatus: 'pending',
        jobStatus: 'open',
        actionableOnly: true,
      });
      if (requestId === accountActivityRefreshRequestRef.current && boss.project === project && accountProfileProject === profileProject) {
        setAccountActivityNewCount(result.total);
      }
    } catch {
      if (requestId === accountActivityRefreshRequestRef.current) setAccountActivityNewCount(0);
    }
  }, [accountProfileProject, accountProfileReady, activeProjectReady, boss.project]);

  useEffect(() => {
    void refreshAccountActivityNewCount();
  }, [refreshAccountActivityNewCount]);

  useEffect(() => {
    const enteredDashboard = activeTab === 'Dashboard' && previousActiveTabRef.current !== 'Dashboard';
    previousActiveTabRef.current = activeTab;
    if (!enteredDashboard || !activeProjectReady) return;
    setDashboardRefreshToken((value) => value + 1);
    void Promise.allSettled([
      boss.refreshDashboardResources(),
      refreshAccountActivityNewCount(),
    ]);
  }, [activeProjectReady, activeTab, boss.refreshDashboardResources, refreshAccountActivityNewCount]);

  const handleAccountActivityDataChanged = useCallback(async (change: AccountActivityDataChange) => {
    const refreshes: Promise<unknown>[] = [
      refreshAccountActivityNewCount(),
      boss.refreshDashboardJobs(),
    ];
    if (change.kind === 'import' && change.mode === 'candidate') refreshes.push(boss.refreshPipeline());
    await Promise.allSettled(refreshes);
  }, [boss.refreshDashboardJobs, boss.refreshPipeline, refreshAccountActivityNewCount]);

  const setActiveTabStable = useCallback((tab: Tab) => {
    navigateToTab(tab);
  }, [navigateToTab]);

  const openDashboardTask = useCallback((tab: Tab, target?: DashboardTaskTarget) => {
    if (tab !== activeTab && !confirmDiscardUnsavedConfig()) return;
    setDashboardTargetRequestId((value) => value + 1);
    setSelectedJobId(tab === 'Jobs' ? target?.jobId ?? null : null);
    setSelectedPipelineKey(tab === 'Pipeline' ? target?.sourceKey ?? '' : '');
    setSelectedEvidenceRequirementId(tab === 'Pipeline' ? target?.requirementId ?? '' : '');
    setSelectedEvidenceTaskId(tab === 'Evidence' ? target?.evidenceTaskId ?? '' : '');
    setSelectedResumeKey(tab === 'Resume' ? target?.sourceKey ?? '' : '');
    setSelectedResumeTarget(tab === 'Resume' ? { sourceKey: target?.sourceKey ?? '' } : null);
    setSelectedStoryDraftId(tab === 'Story' ? target?.draftId ?? '' : '');
    if (tab === 'Interview' && target?.sourceKey) setSelectedInterviewKey(target.sourceKey);
    setActiveTab(tab);
  }, [activeTab, confirmDiscardUnsavedConfig]);

  const startCrawl = async () => {
    if (boss.isConfigDirty && !confirmUnsavedConfig()) return;
    if (await boss.startCrawl()) {
      setLogsDrawerOpen(true);
    }
  };

  useEffect(() => {
    if (!resumeGuideAfterCrawl || !boss.crawlAuthenticated) return;
    setResumeGuideAfterCrawl(false);
    setResumeGuideAutoStartPending(true);
    setLogsDrawerOpen(false);
    setActiveTab('PersonalResume');
  }, [boss.crawlAuthenticated, resumeGuideAfterCrawl]);

  const startLogin = async () => {
    if (boss.isConfigDirty && !confirmUnsavedConfig()) return;
    if (await boss.startLogin()) setLogsDrawerOpen(true);
  };

  const processPartial = async () => {
    if (boss.isConfigDirty && !confirmUnsavedConfig()) return;
    if (await boss.processPartial()) setLogsDrawerOpen(true);
  };

  const stopTask = async () => {
    if (boss.isConfigDirty && !confirmUnsavedConfig()) return;
    await boss.stopTask();
  };

  const openCreateDirection = () => {
    if (!confirmDiscardUnsavedConfig()) return;
    setSelectedDirectionTemplateId(JOB_DIRECTION_TEMPLATES[0].id);
    setDirectionName(JOB_DIRECTION_TEMPLATES[0].defaultName);
    setDirectionCitiesText('');
    setDirectionCreateError('');
    setCreateDirectionOpen(true);
  };

  const selectDirectionTemplate = (template?: JobDirectionTemplate) => {
    setSelectedDirectionTemplateId(template?.id ?? 'custom');
    setDirectionName(template?.defaultName ?? '');
    setDirectionCreateError('');
  };

  const createDirection = async () => {
    const name = directionName.trim();
    if (!name) {
      setDirectionCreateError(t('directions.nameRequired'));
      return;
    }
    if (!directionCitiesText.trim()) {
      setDirectionCreateError(t('directions.cityRequired'));
      return;
    }
    setCreatingDirection(true);
    setDirectionCreateError('');
    try {
      const template = JOB_DIRECTION_TEMPLATES.find((item) => item.id === selectedDirectionTemplateId);
      await boss.createProject(name, buildTemplateSeed(template, name, directionCitiesText));
      setCreateDirectionOpen(false);
      setActiveTab('Scope');
      setScopeGuideAutoStartPending(false);
    } catch (error) {
      setDirectionCreateError((error as Error).message);
    } finally {
      setCreatingDirection(false);
    }
  };

  const pageTitleByTab: Record<Tab, string> = {
    Dashboard: t('nav.dashboard'), Scope: t('nav.scope'), MatchingRules: t('nav.matchingRules'),
    Jobs: t('nav.jobs'), CareerSites: '招聘官网', Pipeline: t('nav.pipeline'),
    Evidence: t('nav.evidence'), PersonalResume: t('nav.personalResume'), Resume: t('nav.resume'), Story: t('nav.story'), AccountActivity: t('accountActivity.title', { defaultValue: 'BOSS 求职记录' }),
    Interview: t('nav.interview'), MockInterview: t('nav.mockInterview'), Logs: t('nav.logs'), Settings: t('nav.settings'),
  };
  const officialJobsCount = boss.jobs.filter((j) => j.isOfficial).length;
  const discoveryActive = activeTab === 'Jobs' || activeTab === 'AccountActivity' || activeTab === 'Scope' || activeTab === 'MatchingRules';
  const resumeActive = activeTab === 'PersonalResume' || activeTab === 'Resume';
  const interviewActive = activeTab === 'Story' || activeTab === 'Interview' || activeTab === 'MockInterview';
  const pendingPipelineCount = boss.pipeline?.counts?.pending || 0;

  const renderWorkspaceSubNav = () => {
    if (discoveryActive) {
      const items: Array<{ tab: Tab; icon: ReactNode; label: string; count?: number; alert?: boolean }> = [
        { tab: 'Jobs', icon: <Briefcase size={14} />, label: t('nav.jobs'), count: boss.jobsTotal || undefined },
        { tab: 'AccountActivity', icon: <ListPlus size={14} />, label: t('accountActivity.menu', { defaultValue: 'BOSS 求职记录' }), count: accountActivityNewCount || undefined, alert: Boolean(accountActivityNewCount) },
        { tab: 'Scope', icon: <Crosshair size={14} />, label: t('nav.scope') },
        { tab: 'MatchingRules', icon: <Tags size={14} />, label: t('nav.matchingRules') },
      ];
      return (
        <div className="workspace-subnav" role="tablist" aria-label={t('nav.stages.discovery')}>
          {items.map((it) => (
            <button
              key={it.tab}
              type="button"
              role="tab"
              aria-selected={activeTab === it.tab}
              onClick={() => navigateToTab(it.tab)}
              className={`workspace-subnav__tab${activeTab === it.tab ? ' workspace-subnav__tab--active' : ''}`}
            >
              {it.icon}
              <span>{it.label}</span>
              {it.count !== undefined && (
                <span className={`workspace-subnav__count${it.alert ? ' workspace-subnav__count--alert' : ''}`}>
                  {it.count > 999 ? `${it.count}` : it.count}
                </span>
              )}
            </button>
          ))}
        </div>
      );
    }
    if (resumeActive) {
      const items: Array<{ tab: Tab; icon: ReactNode; label: string; count?: number }> = [
        { tab: 'PersonalResume', icon: <UserRound size={14} />, label: t('nav.personalResume') },
        { tab: 'Resume', icon: <FileText size={14} />, label: '定制简历生成', count: boss.resumeItems.length || undefined },
      ];
      return (
        <div className="workspace-subnav" role="tablist" aria-label={t('nav.stages.materials')}>
          {items.map((it) => (
            <button
              key={it.tab}
              type="button"
              role="tab"
              aria-selected={activeTab === it.tab}
              onClick={() => navigateToTab(it.tab)}
              className={`workspace-subnav__tab${activeTab === it.tab ? ' workspace-subnav__tab--active' : ''}`}
            >
              {it.icon}
              <span>{it.label}</span>
              {it.count !== undefined && <span className="workspace-subnav__count">{it.count}</span>}
            </button>
          ))}
        </div>
      );
    }
    if (interviewActive) {
      const items: Array<{ tab: Tab; icon: ReactNode; label: string; count?: number }> = [
        { tab: 'Story', icon: <BookOpenText size={14} />, label: t('nav.story') },
        { tab: 'Interview', icon: <MessageSquareText size={14} />, label: t('nav.interview'), count: boss.interviewItems.length || undefined },
        { tab: 'MockInterview', icon: <Sparkles size={14} />, label: t('nav.mockInterview') },
      ];
      return (
        <div className="workspace-subnav" role="tablist" aria-label={t('nav.stages.interview')}>
          {items.map((it) => (
            <button
              key={it.tab}
              type="button"
              role="tab"
              aria-selected={activeTab === it.tab}
              onClick={() => navigateToTab(it.tab)}
              className={`workspace-subnav__tab${activeTab === it.tab ? ' workspace-subnav__tab--active' : ''}`}
            >
              {it.icon}
              <span>{it.label}</span>
              {it.count !== undefined && <span className="workspace-subnav__count">{it.count}</span>}
            </button>
          ))}
        </div>
      );
    }
    return null;
  };

  return (
    <div className="app-shell desktop-shell flex h-screen w-full overflow-hidden font-sans selection:bg-indigo-500/30">
      <aside ref={railRef} className={`app-sidebar desktop-rail${railCollapsed ? ' desktop-rail--collapsed' : ''}`} aria-label="Primary navigation">
        <div className="desktop-rail__header">
          <button type="button" className="desktop-rail__brand-row" onClick={() => navigateToTab('Dashboard')} title="BossFlow">
            <span className="desktop-rail__brand"><Crosshair size={17} /></span>
            {!railCollapsed && <span className="desktop-rail__brand-title">BossFlow</span>}
          </button>
          <button
            type="button"
            onClick={() => setRailCollapsed((v) => !v)}
            className="desktop-rail__collapse-btn"
            title={railCollapsed ? '展开导航栏' : '收起导航栏'}
            aria-label={railCollapsed ? '展开导航栏' : '收起导航栏'}
          >
            {railCollapsed ? <PanelLeftOpen size={14} /> : <PanelLeftClose size={14} />}
          </button>
        </div>
        <nav className="desktop-rail__nav">
          <RailButton icon={<LayoutDashboard size={17} />} label={t('nav.dashboard')} active={activeTab === 'Dashboard'} onClick={() => navigateToTab('Dashboard')} />
          <RailButton
            icon={<Briefcase size={17} />}
            label={t('nav.stages.discovery')}
            active={discoveryActive}
            badge={accountActivityNewCount || undefined}
            badgeAlert={Boolean(accountActivityNewCount)}
            onClick={() => navigateToTab('Jobs')}
          />
          <RailButton
            icon={<Globe size={17} />}
            label="招聘官网"
            active={activeTab === 'CareerSites'}
            badge={officialJobsCount || undefined}
            onClick={() => navigateToTab('CareerSites')}
          />
          <RailButton
            icon={<Inbox size={17} />}
            label={t('nav.pipeline')}
            active={activeTab === 'Pipeline'}
            badge={pendingPipelineCount || undefined}
            onClick={() => navigateToTab('Pipeline')}
          />
          <RailButton
            icon={<UserRound size={17} />}
            label={t('nav.personalResume')}
            active={resumeActive}
            onClick={() => navigateToTab('PersonalResume')}
          />
          <RailButton
            icon={<FileCheck2 size={17} />}
            label={t('nav.evidence')}
            active={activeTab === 'Evidence'}
            onClick={() => navigateToTab('Evidence')}
          />
          <RailButton
            icon={<BookOpenText size={17} />}
            label={t('nav.stages.interview')}
            active={interviewActive}
            onClick={() => navigateToTab('Story')}
          />
        </nav>
        <div className="desktop-rail__footer">
          <RailButton
            icon={<Terminal size={16} />}
            label={t('nav.logs')}
            active={logsDrawerOpen || activeTab === 'Logs'}
            pulseDot={boss.isRunning}
            onClick={() => setLogsDrawerOpen((v) => !v)}
          />
          <RailButton icon={<SettingsIcon size={16} />} label={t('nav.settings')} active={activeTab === 'Settings'} onClick={() => navigateToTab('Settings')} />
          <ThemePicker />
        </div>
      </aside>

      <div className="flex-1 flex flex-col min-w-0">
        <header className="app-header desktop-titlebar">
          <div className="desktop-titlebar__identity">
            <span className="desktop-titlebar__product">BossFlow</span>
            <span className="desktop-titlebar__separator">/</span>
            <span className="desktop-titlebar__page">{pageTitleByTab[activeTab]}</span>
          </div>
          <div className="desktop-titlebar__controls">
            <div className="desktop-project-switcher">
              <select
                aria-label={t('header.project')}
                value={boss.project}
                onChange={(event) => {
                  if (confirmDiscardUnsavedConfig()) void boss.loadConfig(event.target.value);
                }}
                disabled={boss.projects.length === 0}
                className="desktop-project-switcher__select"
              >
                {boss.projects.length === 0 && <option value="">{t('directions.none')}</option>}
                {boss.projects.map((name) => <option value={name} key={name}>{name}</option>)}
              </select>
              <button
                type="button"
                onClick={openCreateDirection}
                className="desktop-titlebar__icon-button"
                title={t('directions.newButton')}
                aria-label={t('directions.newButton')}
              >
                <Plus size={14} />
              </button>
            </div>

            <div className="h-4 w-[1px] bg-zinc-800" />
            <StatusBadge status={boss.status} />
            <div className="h-4 w-[1px] bg-zinc-800" />

            <button
              className="desktop-titlebar__database"
              onClick={() => setDbPathExpanded(!dbPathExpanded)}
              title={boss.config?.dbFilePath || ''}
            >
              <Database size={14} className="shrink-0" />
              <span>
                {dbPathExpanded ? boss.config?.dbFilePath || t('header.noDatabaseLoaded') : boss.config?.dbFileName || t('header.noDatabase')}
              </span>
            </button>
            <div className="desktop-titlebar__secondary-controls">
            <button type="button" onClick={() => setLogsDrawerOpen((v) => !v)} className="desktop-titlebar__icon-button relative" title={t('header.viewLogs')} aria-label={t('header.viewLogs')}>
              <Terminal size={15} />
              {boss.isRunning && <span className="absolute right-1 top-1 h-1.5 w-1.5 rounded-full bg-emerald-400 animate-pulse" />}
            </button>
            {!boss.isRunning ? (
              <button data-guide-target="start-crawl" onClick={startCrawl} disabled={!boss.config || boss.loading} className="desktop-titlebar__primary-action">
                <Play size={14} />
                {t('header.startCrawl')}
              </button>
            ) : (
              <button onClick={stopTask} className="desktop-titlebar__stop-action">
                <Square size={14} />
                {t('header.stopCrawl')}
              </button>
            )}
            </div>
          </div>
        </header>

        {boss.notice && (
          <div className="absolute right-5 top-16 z-50 max-w-md rounded border border-zinc-700 bg-zinc-900 px-4 py-2 text-sm text-zinc-100 shadow-xl">
            {boss.notice}
          </div>
        )}

        {createDirectionOpen && (
          <div className="direction-create-overlay">
            <div className="direction-create-dialog" role="dialog" aria-modal="true" aria-labelledby="direction-create-title">
              <div className="direction-create-dialog__header">
                <div>
                  <span>{t('directions.onboardingEyebrow')}</span>
                  <h2 id="direction-create-title">{t('directions.createTitle')}</h2>
                  <p>{t('directions.createDescription')}</p>
                </div>
                {boss.projects.length > 0 && <button type="button" onClick={() => setCreateDirectionOpen(false)} disabled={creatingDirection} aria-label={t('directions.cancel')}>×</button>}
              </div>
              <div className="direction-create-dialog__body">
                <section className="direction-template-picker">
                  <div className="direction-create-section-heading">
                    <div><strong>{t('directions.templateHeading')}</strong><p>{t('directions.templateHint')}</p></div>
                  </div>
                  <div className="direction-template-grid">
                    {JOB_DIRECTION_TEMPLATES.map((template) => {
                      const TemplateIcon = {
                        sparkles: Sparkles,
                        product: LayoutDashboard,
                        frontend: PanelsTopLeft,
                        backend: Server,
                        data: ChartNoAxesCombined,
                        embedded: Cpu,
                      }[template.icon];
                      const selected = selectedDirectionTemplateId === template.id;
                      return (
                        <button key={template.id} type="button" aria-pressed={selected} className={selected ? 'direction-template-card direction-template-card--selected' : 'direction-template-card'} onClick={() => selectDirectionTemplate(template)}>
                          <span className="direction-template-card__icon"><TemplateIcon size={17} /></span>
                          <span className="direction-template-card__copy"><strong>{t(template.titleKey)}</strong><small>{t(template.descriptionKey)}</small></span>
                        </button>
                      );
                    })}
                    <button type="button" aria-pressed={selectedDirectionTemplateId === 'custom'} className={selectedDirectionTemplateId === 'custom' ? 'direction-template-card direction-template-card--selected' : 'direction-template-card'} onClick={() => selectDirectionTemplate()}>
                      <span className="direction-template-card__icon"><Code2 size={17} /></span>
                      <span className="direction-template-card__copy"><strong>{t('directions.customTitle')}</strong><small>{t('directions.customDescription')}</small></span>
                    </button>
                  </div>
                </section>

                <section className="direction-target-setup">
                  <div className="direction-create-section-heading"><div><strong>{t('directions.setupHeading')}</strong></div></div>
                  <label htmlFor="direction-name">{t('directions.nameLabel')}</label>
                  <input id="direction-name" value={directionName} onChange={(event) => setDirectionName(event.target.value)} placeholder={t('directions.namePlaceholder')} />
                  {selectedDirectionTemplateId !== 'custom' && (() => {
                    const template = JOB_DIRECTION_TEMPLATES.find((item) => item.id === selectedDirectionTemplateId);
                    return template ? (
                      <div className="direction-template-keywords">
                        <span>{t('directions.templateKeywords')}</span>
                        <div>{template.keywords.map((keyword) => <small key={keyword}>{keyword}</small>)}</div>
                      </div>
                    ) : null;
                  })()}
                  <label>{t('directions.targetCities')}</label>
                  <CitySelector compact showAdvanced={false} value={directionCitiesText} onChange={(citiesText) => { setDirectionCitiesText(citiesText); setDirectionCreateError(''); }} />
                  {directionCreateError && <p className="direction-create-error">{directionCreateError}</p>}
                </section>
              </div>
              <div className="direction-create-dialog__footer">
                {boss.projects.length > 0 && <button className="direction-create-cancel" onClick={() => setCreateDirectionOpen(false)} disabled={creatingDirection}>{t('directions.cancel')}</button>}
                <button className="direction-create-submit" onClick={() => void createDirection()} disabled={creatingDirection}>
                  {creatingDirection ? t('directions.creating') : t('directions.createAction')}
                </button>
              </div>
            </div>
          </div>
        )}

        {crawlGuideOpen && (
          <GuidedTour
            steps={[{
              target: 'start-crawl',
              title: t('directions.crawlTour.title'),
              body: t('directions.crawlTour.body'),
            }]}
            activeStep={0}
            onStepChange={() => undefined}
            onClose={() => setCrawlGuideOpen(false)}
            nextLabel={t('directions.crawlTour.finish')}
            previousLabel={t('directions.crawlTour.finish')}
            finishLabel={t('directions.crawlTour.finish')}
            skipLabel={t('directions.crawlTour.skip')}
            progressLabel={(current, total) => t('directions.crawlTour.progress', { current, total })}
          />
        )}

        {renderWorkspaceSubNav()}

        <main className="app-main flex-1 overflow-auto bg-zinc-950 p-4 lg:p-5">
          <div className={isWideWorkspace ? 'h-full w-full min-w-0' : 'max-w-6xl mx-auto h-full'}>
            <Suspense fallback={<PageLoading label={currentLanguage.startsWith('zh') ? '加载页面...' : 'Loading page...'} />}>
              {activeTab === 'Dashboard' && boss.config && (
                <Dashboard
                  config={boss.config}
                  jobs={boss.dashboardJobs}
                  pipeline={boss.pipeline}
                  evidenceOverview={boss.evidenceOverview}
                  setActiveTab={navigateToTab}
                  onOpenTask={openDashboardTask}
                  recentLogs={boss.recentLogs}
                  onLoadStoryDrafts={boss.loadInterviewStoryDrafts}
                  accountActivityNewCount={accountActivityNewCount}
                  refreshToken={dashboardRefreshToken}
                />
              )}
              {activeTab === 'Scope' && boss.config && (
                <Scope
                  config={boss.config}
                  updateConfig={boss.updateConfig}
                  onSave={boss.saveConfig}
                  onReload={() => {
                    if (boss.config && confirmDiscardUnsavedConfig()) void boss.loadConfig(boss.config.project);
                  }}
                  onLogin={startLogin}
                  onProcessPartial={processPartial}
                  autoStartGuide={scopeGuideAutoStartPending}
                  onAutoStartGuideHandled={() => setScopeGuideAutoStartPending(false)}
                  onGuideComplete={() => {
                    setMatchingGuideAutoStartPending(true);
                    setActiveTab('MatchingRules');
                  }}
                />
              )}
              {activeTab === 'MatchingRules' && boss.config && (
                <Rules
                  config={boss.config}
                  updateConfig={boss.updateConfig}
                  onSave={boss.saveConfig}
                  autoStartGuide={matchingGuideAutoStartPending}
                  onAutoStartGuideHandled={() => setMatchingGuideAutoStartPending(false)}
                  onGuideComplete={() => {
                    setResumeGuideAfterCrawl(true);
                    setCrawlGuideOpen(true);
                  }}
                />
              )}
              {activeTab === 'Settings' && (
                <Settings
                  onUpdated={() => undefined}
                />
              )}
              {activeTab === 'Jobs' && (
                <Jobs
                  project={boss.project}
                  jobs={boss.jobs}
                  total={boss.jobsTotal}
                  search={boss.jobSearch}
                  setSearch={boss.setJobSearch}
                  sortByScore={boss.sortJobsByScore}
                  setSortByScore={boss.setSortJobsByScore}
                  onRefresh={() => boss.refreshJobs()}
                  onExport={boss.exportJobs}
                  onScoreJobs={boss.scoreJobs}
                  onUpdateLiveStatus={(jobIds, limit) => boss.updateJobLiveStatus({ jobIds, limit })}
                  scoringJobIds={boss.jobScoringIds}
                  taskRunning={boss.isRunning}
                  selectedJobId={selectedJobId}
                  targetRequestId={dashboardTargetRequestId}
                  onAddToPipeline={async (jobs, autoFineReview) => {
                    if (await boss.addJobsToPipeline(jobs.map((job) => job.id), autoFineReview)) navigateToTab('Pipeline');
                  }}
                  onQuickAddToPipeline={(job, autoFineReview) => {
                    void boss.addJobsToPipeline([job.id], autoFineReview);
                  }}
                  pipeline={boss.pipeline}
                  onOpenPipelineItem={(sourceKey) => {
                    setDashboardTargetRequestId((value) => value + 1);
                    setSelectedPipelineKey(sourceKey);
                    navigateToTab('Pipeline');
                  }}
                  autoShortlist={boss.config?.autoShortlist ?? true}
                  onToggleAutoShortlist={(enabled) => {
                    void boss.saveConfig({ autoShortlist: enabled });
                  }}
                  accountActivityNewCount={accountActivityNewCount}
                  taskStatus={boss.status}
                  onStartBatchAutoGreeting={boss.startBatchAutoGreeting}
                  onStopTask={() => { void boss.stopTask(); }}
                  onShowNotice={boss.showNotice}
                  onOpenCareerSites={() => navigateToTab('CareerSites')}
                  externalSourceFilter={jobsSourcePreset}
                  onExternalSourceFilterApplied={() => setJobsSourcePreset('')}
                />
              )}
              {activeTab === 'CareerSites' && (
                <CareerSites
                  project={boss.project}
                  jobs={boss.jobs}
                  pipeline={boss.pipeline}
                  taskRunning={boss.isRunning}
                  taskStatus={boss.status}
                  onStopTask={() => { void boss.stopTask(); }}
                  onRefreshJobs={() => { void boss.refreshJobs(); }}
                  onAddToPipeline={(job, autoFineReview) => {
                    void boss.addJobsToPipeline([job.id], autoFineReview);
                  }}
                  onOpenPipelineItem={(sourceKey) => {
                    setDashboardTargetRequestId((value) => value + 1);
                    setSelectedPipelineKey(sourceKey);
                    navigateToTab('Pipeline');
                  }}
                  onOpenMatchingRules={() => navigateToTab('MatchingRules')}
                  onOpenJobsForSource={(src) => {
                    setJobsSourcePreset(src);
                    navigateToTab('Jobs');
                  }}
                  onShowNotice={boss.showNotice}
                />
              )}
              {activeTab === 'AccountActivity' && (
                activeProjectReady && accountProfileReady ? (
                  <AccountActivity
                    project={boss.project}
                    profileProject={accountProfileProject}
                    onAddToPipeline={async (jobIds) => {
                      if (await boss.addJobsToPipeline(jobIds, true)) navigateToTab('Pipeline');
                    }}
                    onDataChanged={handleAccountActivityDataChanged}
                    onOpenLoginSettings={() => navigateToTab('Settings')}
                    taskRunning={boss.isRunning}
                  />
                ) : <PageLoading label="正在加载求职目标…" />
              )}
              {activeTab === 'Pipeline' && (
                <Pipeline
                  pipeline={boss.pipeline}
                  evidenceOverview={boss.evidenceOverview}
                  evidenceLoading={boss.evidenceLoading}
                  evidenceError={boss.evidenceError}
                  onClassifyEvidenceCoverage={boss.classifyEvidenceCoverage}
                  onCreateEvidenceItem={boss.createEvidenceItem}
                  onUpdateEvidenceItem={boss.updateEvidenceItem}
                  onConfirmEvidenceItem={boss.confirmEvidenceItem}
                  onOpenPersonalResume={() => navigateToTab('PersonalResume')}
                  onOpenEvidenceProfile={() => navigateToTab('Evidence')}
                  onRefresh={() => { void boss.refreshPipeline(); }}
                  onLlmEvaluate={(sourceKey) => { void boss.llmEvaluatePipelineItem(sourceKey); }}
                  llmEvaluatingKeys={boss.llmEvaluatingKeys}
                  resumeSuggestingKeys={boss.resumeSuggestingKeys}
                  interviewPreparingKeys={boss.interviewPreparingKeys}
                  sortByLlmScore={boss.sortPipelineByLlmScore}
                  setSortByLlmScore={boss.setSortPipelineByLlmScore}
                  onLoadJobDetail={boss.loadJobDetail}
                  onLoadReport={boss.loadPipelineReport}
                  onLoadGreetingDraft={boss.loadGreetingDraft}
                  onSaveGreetingDraft={boss.saveGreetingDraft}
                  onPreflightGreeting={boss.preflightGreeting}
                  onPrepareGreeting={boss.prepareGreeting}
                  onGenerateResumeSuggestions={boss.generateResumeSuggestions}
                  onLoadResumeSuggestion={boss.loadResumeSuggestion}
                  onGenerateInterviewPrep={boss.generateInterviewPrep}
                  onLoadInterviewPrep={boss.loadInterviewPrep}
                  onUpdateStatus={boss.updatePipelineStatus}
                  onDeleteItem={boss.deletePipelineItem}
                  onOpenResumeMaterials={(target) => {
                    setDashboardTargetRequestId((value) => value + 1);
                    setSelectedResumeKey(target.sourceKey || '');
                    setSelectedResumeTarget(target);
                    void boss.refreshResumeItems();
                    setActiveTabStable('Resume');
                  }}
                  targetSourceKey={selectedPipelineKey}
                  targetRequirementId={selectedEvidenceRequirementId}
                  targetRequestId={dashboardTargetRequestId}
                  project={boss.project}
                  taskRunning={boss.isRunning}
                  taskStatus={boss.status}
                  onAutoSendGreeting={boss.startAutoGreeting}
                  onStartBatchAutoGreeting={boss.startBatchAutoGreeting}
                  onStopTask={() => { void boss.stopTask(); }}
                  onBatchDeleteItems={boss.batchDeletePipelineItems}
                  onPinItems={boss.pinPipelineItems}
                  onBatchLlmEvaluate={(keys) => { void boss.queueLlmEvaluatePipelineItems(keys); }}
                  onShowNotice={boss.showNotice}
                />
              )}
              {activeTab === 'Evidence' && (
                <Evidence
                  overview={boss.evidenceOverview}
                  loading={boss.evidenceLoading}
                  error={boss.evidenceError}
                  onRefresh={() => { void boss.refreshEvidenceOverview(); }}
                  onCreateEvidenceItem={boss.createEvidenceItem}
                  onUpdateEvidenceItem={boss.updateEvidenceItem}
                  onConfirmEvidenceItem={boss.confirmEvidenceItem}
                  onClassifyCapability={boss.classifyCapability}
                  onCreateEvidenceTask={boss.createEvidenceTask}
                  onUpdateEvidenceTask={boss.updateEvidenceTask}
                  targetTaskId={selectedEvidenceTaskId}
                  targetRequestId={dashboardTargetRequestId}
                />
              )}
              {activeTab === 'Resume' && (
                <Resume
                  items={boss.resumeItems}
                  evidenceOverview={boss.evidenceOverview}
                  draftingKeys={boss.resumeDraftingKeys}
                  onRefresh={() => { void boss.refreshResumeItems(); }}
                  onLoadSuggestion={boss.loadResumeSuggestion}
                  onLoadDraft={boss.loadResumeDraft}
                  onGenerateDraft={boss.generateResumeDraft}
                  selectedSourceKey={selectedResumeKey}
                  selectedTarget={selectedResumeTarget}
                  targetRequestId={dashboardTargetRequestId}
                  onTargetApplied={() => {
                    setSelectedResumeKey('');
                    setSelectedResumeTarget(null);
                  }}
                />
              )}
              {activeTab === 'PersonalResume' && (
                <PersonalResume
                  project={boss.project}
                  items={boss.resumeItems}
                  onRefreshItems={() => { void boss.refreshResumeItems(); }}
                  onLoadDraft={boss.loadResumeDraft}
                  onSaveDraft={boss.saveResumeDraft}
                  onDirtyChange={setPersonalResumeDirty}
                  onOpenCapabilityProfile={() => navigateToTab('Evidence')}
                  autoStartGuide={resumeGuideAutoStartPending}
                  onAutoStartGuideHandled={() => setResumeGuideAutoStartPending(false)}
                />
              )}
              {activeTab === 'Story' && (
                <Story
                  project={boss.project}
                  onLoadStoryBank={boss.loadInterviewStoryBank}
                  onSaveStoryBank={boss.saveInterviewStoryBank}
                  onLoadStoryDrafts={boss.loadInterviewStoryDrafts}
                  onSaveStoryDrafts={boss.saveInterviewStoryDrafts}
                  onPromoteStoryDraft={boss.promoteInterviewStoryDraft}
                  selectedDraftId={selectedStoryDraftId}
                  targetRequestId={dashboardTargetRequestId}
                />
              )}
              {activeTab === 'Interview' && (
                <Interview
                  items={boss.interviewItems}
                  evidenceOverview={boss.evidenceOverview}
                  preparingKeys={boss.interviewPreparingKeys}
                  selectedKey={selectedInterviewKey}
                  onSelectedKeyChange={setSelectedInterviewKey}
                  onRefresh={() => { void boss.refreshInterviewItems(); }}
                  onLoadStoryBank={boss.loadInterviewStoryBank}
                  onLoadStoryDrafts={boss.loadInterviewStoryDrafts}
                  onSaveStoryDrafts={boss.saveInterviewStoryDrafts}
                  onOpenStory={() => setActiveTabStable('Story')}
                  onOpenStoryDraft={(draftId) => {
                    setDashboardTargetRequestId((value) => value + 1);
                    setSelectedStoryDraftId(draftId);
                    setActiveTabStable('Story');
                  }}
                  onLoadPrep={boss.loadInterviewPrep}
                  onGeneratePrep={boss.generateInterviewPrep}
                  onOpenMockInterview={(sourceKey, view) => {
                    if (sourceKey) setSelectedInterviewKey(sourceKey);
                    setMockInterviewInitialView(view);
                    setActiveTabStable('MockInterview');
                  }}
                />
              )}
              {activeTab === 'MockInterview' && (
                <MockInterview
                  project={boss.project}
                  item={boss.interviewItems.find((item) => item.sourceKey === selectedInterviewKey) || boss.interviewItems[0] || null}
                  initialView={mockInterviewInitialView}
                  onBack={() => setActiveTabStable('Interview')}
                  onOpenStoryDraft={(draftId) => {
                    setDashboardTargetRequestId((value) => value + 1);
                    setSelectedStoryDraftId(draftId);
                    setActiveTabStable('Story');
                  }}
                />
              )}
              {activeTab === 'Logs' && <Logs status={boss.status} logs={boss.parsedLogs} />}
            </Suspense>
          </div>
        </main>

        {commonErrorAlert && (
          <div
            className="fixed inset-0 z-[90] flex items-center justify-center bg-black/55 px-4 backdrop-blur-[1px]"
            onClick={() => setCommonErrorAlert(null)}
          >
            <div
              className="w-full max-w-md rounded-xl border border-red-900/50 bg-zinc-950 p-5 shadow-2xl"
              role="alertdialog"
              aria-modal="true"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-red-900/50 bg-red-950/40 text-red-400">
                    <AlertTriangle size={18} />
                  </div>
                  <div>
                    <h3 className="text-base font-semibold text-zinc-100">{commonErrorAlert.title}</h3>
                    <p className="mt-1.5 text-xs leading-relaxed text-zinc-400">
                      {commonErrorAlert.description}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setCommonErrorAlert(null)}
                  className="rounded p-1 text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
                  aria-label="关闭提示"
                >
                  <X size={16} />
                </button>
              </div>
              {commonErrorAlert.rawDetail && (
                <div className="mt-3 max-h-24 overflow-y-auto break-all rounded-lg border border-zinc-800 bg-zinc-900/60 px-3 py-2 font-mono text-[11px] leading-relaxed text-zinc-400">
                  {commonErrorAlert.rawDetail}
                </div>
              )}
              <div className="mt-4 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setCommonErrorAlert(null)}
                  className="career-btn"
                >
                  我知道了
                </button>
                {commonErrorAlert.action && (
                  <button
                    type="button"
                    onClick={() => {
                      const action = commonErrorAlert.action;
                      setCommonErrorAlert(null);
                      if (action === 'settings') navigateToTab('Settings');
                      else if (action === 'scope') navigateToTab('Scope');
                      else if (action === 'logs') setLogsDrawerOpen(true);
                    }}
                    className="career-btn career-btn--primary"
                  >
                    {commonErrorAlert.actionLabel || '前往处理'}
                  </button>
                )}
              </div>
            </div>
          </div>
        )}

        {logsDrawerOpen && (
          <>
            <div className="logs-drawer-backdrop" onClick={() => setLogsDrawerOpen(false)} />
            <aside className="logs-drawer" role="dialog" aria-label={t('nav.logs')}>
              <div className="logs-drawer__header">
                <div className="flex items-center gap-2 text-sm font-semibold text-zinc-100">
                  <Terminal size={15} className="text-indigo-400" />
                  <span>{t('nav.logs')}</span>
                  <StatusBadge status={boss.status} />
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setLogsDrawerOpen(false);
                      navigateToTab('Logs');
                    }}
                    className="desktop-titlebar__icon-button"
                    title="全屏查看日志页"
                    aria-label="全屏查看日志页"
                  >
                    <Maximize2 size={14} />
                  </button>
                  <button
                    type="button"
                    onClick={() => setLogsDrawerOpen(false)}
                    className="desktop-titlebar__icon-button"
                    title="收起日志抽屉"
                    aria-label="收起日志抽屉"
                  >
                    <X size={15} />
                  </button>
                </div>
              </div>
              <div className="min-h-0 flex-1 p-3">
                <Suspense fallback={<PageLoading label="加载日志…" />}>
                  <Logs status={boss.status} logs={boss.parsedLogs} />
                </Suspense>
              </div>
            </aside>
          </>
        )}
      </div>
    </div>
  );
}
