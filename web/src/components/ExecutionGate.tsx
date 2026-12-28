export default function ExecutionGate() {
  return <div className="banner gate-banner" role="alert">执行权限尚未开启。请在本机 PowerShell 设置 <code>$env:YCFS_ENABLE_LOCAL_EXECUTION='1'</code> 后启动后端，并通过 localhost / 127.0.0.1 回环地址访问工作台。</div>;
}
