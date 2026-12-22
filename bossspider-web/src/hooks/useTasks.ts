import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { bossApi } from '../api';
import type { BatchAutoGreetingRequest, GreetingAutoSendRequest, JobLiveStatusUpdateRequest, Status } from '../types';
import { parseLog } from '../utils';
import { emitCommonErrorAlert } from '../utils/commonErrors';

type TaskRequestBody = Record<string, unknown>;

export function useTasks({
  configReady,
  refreshJobs,
  refreshDashboardJobs,
  refreshPipeline,
  refreshEvidenceOverview,
  hasBackgroundAutoEval = false,
  requestBody,
  showNotice,
  t,
}: {
  configReady: boolean;
  refreshJobs: (silent?: boolean) => Promise<void>;
  refreshDashboardJobs: () => Promise<unknown>;
  refreshPipeline?: () => Promise<unknown>;
  refreshEvidenceOverview?: () => Promise<unknown>;
  hasBackgroundAutoEval?: boolean;
  requestBody: () => TaskRequestBody;
  showNotice: (message: string) => void;
  t: (key: string, options?: Record<string, unknown>) => string;
}) {
  const [status, setStatus] = useState<Status>('ready');
  const [crawlAuthenticated, setCrawlAuthenticated] = useState(false);
  const [logs, setLogs] = useState<string[]>([]);
  const firstStatusLoad = useRef(true);
  const wasRunningRef = useRef(false);
  const liveTickRef = useRef(0);
  const seenLogCountRef = useRef(0);
  const lastLogTailRef = useRef('');

  const parsedLogs = useMemo(() => logs.map(parseLog), [logs]);
  const recentLogs = parsedLogs.slice(-6);
  const isRunning = status !== 'ready' && status !== 'stopped' && status !== 'failed';

  useEffect(() => {
    const timer = window.setInterval(async () => {
      try {
        const data = await bossApi.getTaskStatus();
        setStatus(data.status || (data.running ? 'crawling' : 'ready'));
        setCrawlAuthenticated(Boolean(data.crawlAuthenticated));
        const nextLogs = data.logs || [];
        if (nextLogs.length < seenLogCountRef.current) {
          seenLogCountRef.current = 0;
        }
        if (!firstStatusLoad.current && nextLogs.length > seenLogCountRef.current) {
          const addedLogs = nextLogs.slice(seenLogCountRef.current);
          for (const line of addedLogs) {
            if (emitCommonErrorAlert(line)) break;
          }
        }
        seenLogCountRef.current = nextLogs.length;
        setLogs(nextLogs);
        const liveTask = data.running && (data.status === 'crawling' || data.status === 'career-sync' || data.status === 'processing-partial' || data.status === 'auto-greeting');
        if (liveTask || hasBackgroundAutoEval) {
          liveTickRef.current += 1;
          if (liveTickRef.current % 4 === 0) {
            await Promise.allSettled([
              refreshJobs(true),
              refreshDashboardJobs(),
              ...(refreshPipeline ? [refreshPipeline()] : []),
              ...(refreshEvidenceOverview ? [refreshEvidenceOverview()] : []),
            ]);
          }
        } else {
          liveTickRef.current = 0;
        }
        const prevTail = lastLogTailRef.current;
        const nextTail = nextLogs.length ? nextLogs[nextLogs.length - 1] : '';
        lastLogTailRef.current = nextTail;
        const fastTaskCompleted = !firstStatusLoad.current
          && !data.running
          && nextTail !== prevTail
          && (nextTail.includes('任务结束') || nextTail.includes('巡检汇总'));
        if ((!firstStatusLoad.current && wasRunningRef.current && !data.running) || fastTaskCompleted) {
          await Promise.allSettled([
            refreshJobs(true),
            refreshDashboardJobs(),
            ...(refreshPipeline ? [refreshPipeline()] : []),
            ...(refreshEvidenceOverview ? [refreshEvidenceOverview()] : []),
          ]);
        }
        wasRunningRef.current = data.running;
        firstStatusLoad.current = false;
      } catch {
        // Avoid noisy UI while the backend is starting.
      }
    }, 1500);

    return () => window.clearInterval(timer);
  }, [hasBackgroundAutoEval, refreshDashboardJobs, refreshEvidenceOverview, refreshJobs, refreshPipeline]);

  const startCrawl = useCallback(async () => {
    if (!configReady) return false;
    try {
      await bossApi.startCrawl(requestBody());
      wasRunningRef.current = true;
      setStatus('crawling');
      setCrawlAuthenticated(false);
      return true;
    } catch (error) {
      showNotice(t('notices.startFailed', { error: (error as Error).message }));
      return false;
    }
  }, [configReady, requestBody, showNotice, t]);

  const startLogin = useCallback(async () => {
    try {
      await bossApi.startLogin(requestBody());
      wasRunningRef.current = true;
      setStatus('login');
      return true;
    } catch (error) {
      showNotice(t('notices.loginStartFailed', { error: (error as Error).message }));
      return false;
    }
  }, [requestBody, showNotice, t]);

  const processPartial = useCallback(async () => {
    try {
      await bossApi.processPartial(requestBody());
      wasRunningRef.current = true;
      setStatus('processing-partial');
      return true;
    } catch (error) {
      showNotice(t('notices.processPartialFailed', { error: (error as Error).message }));
      return false;
    }
  }, [requestBody, showNotice, t]);

  const startLiveStatusUpdate = useCallback(async (body: JobLiveStatusUpdateRequest) => {
    try {
      await bossApi.updateJobLiveStatus(body);
      wasRunningRef.current = true;
      setStatus('live-status');
      return true;
    } catch (error) {
      showNotice(t('notices.liveStatusStartFailed', { error: (error as Error).message }));
      return false;
    }
  }, [showNotice, t]);

  const startAutoGreeting = useCallback(async (body: GreetingAutoSendRequest) => {
    try {
      const res = await bossApi.autoSendGreeting(body);
      wasRunningRef.current = true;
      setStatus('auto-greeting');
      showNotice(
        res.mode === 'custom'
          ? '已启动自动打招呼：正在浏览器中发送定制对位话术…'
          : '已启动自动打招呼：正在触发“立即沟通”发送 BOSS 默认招呼语…',
      );
      return res;
    } catch (error) {
      showNotice(`自动打招呼启动失败：${(error as Error).message}`);
      return null;
    }
  }, [showNotice]);

  const startBatchAutoGreeting = useCallback(async (body: BatchAutoGreetingRequest) => {
    try {
      const res = await bossApi.startBatchAutoGreeting(body);
      wasRunningRef.current = true;
      setStatus('auto-greeting');
      const skipInfo = res.skippedCommunicated ? `（自动跳过已沟通过 ${res.skippedCommunicated} 个）` : '';
      showNotice(`批量自动打招呼已启动：共 ${res.queued} 个岗位进入队列${skipInfo}`);
      return res;
    } catch (error) {
      showNotice(`批量自动打招呼启动失败：${(error as Error).message}`);
      return null;
    }
  }, [showNotice]);

  const stopTask = useCallback(async () => {
    try {
      await bossApi.stopTask();
      setStatus('stopping');
      return true;
    } catch (error) {
      showNotice(t('notices.stopFailed', { error: (error as Error).message }));
      return false;
    }
  }, [showNotice, t]);

  return {
    status,
    crawlAuthenticated,
    logs,
    parsedLogs,
    recentLogs,
    isRunning,
    startCrawl,
    startLogin,
    processPartial,
    startLiveStatusUpdate,
    startAutoGreeting,
    startBatchAutoGreeting,
    stopTask,
  };
}
