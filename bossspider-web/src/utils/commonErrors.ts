export type CommonErrorAction = 'settings' | 'scope' | 'logs';

export type CommonErrorAlert = {
  code: string;
  title: string;
  description: string;
  rawDetail: string;
  action?: CommonErrorAction;
  actionLabel?: string;
};

export function matchCommonError(rawMessage: string): CommonErrorAlert | null {
  const text = String(rawMessage || '').trim();
  if (!text) return null;
  const lower = text.toLowerCase();

  // 1. LLM Insufficient Balance (402)
  if (
    lower.includes('insufficient_balance')
    || lower.includes('insufficient balance')
    || lower.includes('insufficient_quota')
    || lower.includes('exceeded your current quota')
    || (lower.includes('llm api failed') && lower.includes('(402)'))
    || text.includes('余额不足')
  ) {
    return {
      code: 'llm_insufficient_balance',
      title: '大模型账户余额不足',
      description: '调用大模型接口失败（HTTP 402 余额不足），岗位自动精评或材料生成未能完成。请前往对应模型平台充值，或在「系统设置」中切换其他已配置的 LLM 服务。',
      rawDetail: text.slice(0, 360),
      action: 'settings',
      actionLabel: '前往切换 LLM 配置',
    };
  }

  // 2. LLM API Key Invalid / Unauthorized (401)
  if (
    lower.includes('invalid_api_key')
    || lower.includes('authentication_error')
    || lower.includes('incorrect api key')
    || (lower.includes('llm api failed') && lower.includes('(401)'))
  ) {
    return {
      code: 'llm_invalid_key',
      title: '大模型 API Key 无效或已过期',
      description: '大模型服务鉴权失败（HTTP 401）。请前往「系统设置」核对 API Key、接口地址或切换其他可用配置。',
      rawDetail: text.slice(0, 360),
      action: 'settings',
      actionLabel: '前往系统设置检查',
    };
  }

  // 3. LLM Rate Limit (429)
  if (
    lower.includes('rate_limit')
    || lower.includes('too many requests')
    || (lower.includes('llm api failed') && lower.includes('(429)'))
  ) {
    return {
      code: 'llm_rate_limit',
      title: '大模型接口触发频率限制',
      description: '短时间内请求过于频繁（HTTP 429），部分后台精评或生成任务被限流。请稍后重试，或在「系统设置」中更换并发额度更高的模型。',
      rawDetail: text.slice(0, 360),
      action: 'settings',
      actionLabel: '前往系统设置',
    };
  }

  // 4. LLM Model Not Found / Server Error
  if (
    lower.includes('model_not_found')
    || (lower.includes('llm api failed') && (lower.includes('(404)') || lower.includes('(500)') || lower.includes('(503)')))
  ) {
    return {
      code: 'llm_service_error',
      title: '大模型服务调用异常',
      description: '所配置的模型名称不可用或上游接口暂时故障。请前往「系统设置」测试连接或切换其他模型配置。',
      rawDetail: text.slice(0, 360),
      action: 'settings',
      actionLabel: '前往系统设置',
    };
  }

  // 5. BOSS Auth Expired
  if (
    lower.includes('server_auth_failed')
    || text.includes('BOSS 鉴权失败')
    || text.includes('Cookie 已失效')
    || text.includes('未检测到 BOSS 登录')
  ) {
    return {
      code: 'boss_auth_expired',
      title: 'BOSS 直聘登录状态已失效',
      description: '当前账号登录态不可用，请前往「采集配置」重新扫码登录 BOSS 直聘后再继续。',
      rawDetail: text.slice(0, 360),
      action: 'scope',
      actionLabel: '前往采集配置',
    };
  }

  // 6. Browser Connection Failed
  if (text.includes('浏览器连接失败')) {
    return {
      code: 'browser_connect_failed',
      title: '内置浏览器启动或连接失败',
      description: '未能连接到本地 Chrome 调试端口，可能是残留浏览器进程占用或系统安全软件拦截所致。可尝试关闭多余浏览器窗口后重试。',
      rawDetail: text.slice(0, 360),
      action: 'logs',
      actionLabel: '查看运行日志',
    };
  }

  return null;
}

export function emitCommonErrorAlert(rawMessage: string): boolean {
  const matched = matchCommonError(rawMessage);
  if (!matched) return false;
  window.dispatchEvent(new CustomEvent<CommonErrorAlert>('bossflow:common-error', { detail: matched }));
  return true;
}
