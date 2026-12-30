GitHub sign-in and SOP backend integration notes
==============================================

New public sign-in endpoints: GET /api/auth/github/status, GET /api/auth/github/start,
GET /api/auth/github/callback, POST /api/auth/github/token. PUT /api/auth/github/config
and POST /api/auth/github/local-cli require loopback peer, loopback Host/Origin, and
YCFS_ENABLE_LOCAL_EXECUTION=1. OAuth state is cookie-bound, one-use, and expires in
600 seconds. Tokens are transient. Only verified GitHub email can link an existing
local account. First trusted loopback GitHub sign-in may bootstrap an administrator;
demo@local is never promoted or linked.

SOP project creation takes name, ssh_host_id, remote_root, local_work_dir,
sop_template, isolation_mode, env_spec, max_mem_gb, max_threads, max_pull_mb and
optional auto_plot_prompt. env_spec is a fixed conda environment name, container
image, or uv project path. Resource limits default to 8 GB, 4 threads, and 100 MB
aggregate deliverable pull. A local directory must belong to the current user's
session or workspaces/sop-user-<user_id>. Project deletion deletes metadata only.

Remote prerequisites: Linux with bash, flock, ionice, nice, nohup, GNU coreutils,
python3, and the selected environment/container runner. Environments/images must
already exist: the submit interface does not install packages or create Conda envs.
The backend accepts only its explicit bioinformatics executable allowlist, not
arbitrary Python/R/shell scripts. Conda/uv resource fencing is not a hostile-code
OS security sandbox; Docker additionally has a read-only raw-input bind and no
network. Remote control folders must not be symlinks, and init checks the existing
manifest instead of silently changing environments.

The job wrapper serializes with both project and per-host user I/O locks, invokes
hdd_run or ionice/nice, and writes atomic single-file status updates. Poll performs
only a bounded status-file read and a 40-line log tail. Pull lists deliverables at
one level, skips directories/symlinks and heavy raw extensions, and downloads files
sequentially within the aggregate size budget. Upload refuses existing raw files,
workspace escapes and files exceeding 5 GB, then marks uploaded files read-only.

Three SOP MCP tools are also exposed. Authenticated /api/mcp/call requests run these
under the authenticated user's identity with the loopback execution gate. Standalone
stdio requires trusted launcher environment YCFS_SOP_USER_ID=<database user id> and
YCFS_ENABLE_LOCAL_EXECUTION=1. A user_id tool argument never grants identity.

Provider and remote behavior is verified with mocks; no actual remote server was
accessed and no real GitHub token/OAuth secret was used during implementation.
