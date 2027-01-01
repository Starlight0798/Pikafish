# SkyRule 双平台原生发布

同一提交、同一 NNUE，分别在 macOS arm64 和 Windows x64 编译、执行 PGO 训练和验收。工作台只导入经过校验的产物，不在打包时重新编译引擎。以下命令从 Pikafish 仓库根目录执行。

## 本地构建

- macOS 26+：Apple Silicon 原生终端、Xcode 命令行工具、Apple Clang 和匹配的 `llvm-profdata`。`bash scripts/build-m4.sh` → `src/pikafish-m4-sky/pikafish`。保留 4 线程、256 MiB 的 M4 默认值。
- Windows x64：支持 AVX2、BMI1、POPCNT 的 CPU，Git for Windows 的 Git Bash，MinGW-w64 GCC 11.2.0 POSIX/SEH rev3。使用[固定工具链](https://github.com/cristianadam/mingw-builds/releases/download/v11.2.0-rev3/x86_64-11.2.0-release-posix-seh-rt_v9-rev3.7z)，先验证压缩包 SHA-256 `152c6d28deb7107ac67257bb21edf80f650b85567c5baf9a23d211a35dfbcc49`，再解压。将 `mingw64/bin` 放在 PATH 最前。若 `mingw32-make.exe` 已改名为 `make.exe`，省略 `MAKE=mingw32-make`。

```bash
export PATH="/c/tools/mingw64/bin:$PATH"  # 按实际目录调整
MAKE=mingw32-make bash scripts/build-windows.sh
python tests/verify_release.py src/pikafish-win-x86-64-avx2/pikafish.exe \
  --starts 100 --report src/pikafish-win-x86-64-avx2/verification.json
```

两个构建脚本都接受可选输出目录（不要指向工作台或安装目录），`JOBS` 默认为 4。Windows 默认 `ARCH=x86-64-avx2 PGO=yes LTO=yes`，也可指定 `ARCH=x86-64-bmi2`、`PGO=no` 或 `LTO=no` 做对照，不作为正式包输入。脚本隔离中间文件、独立训练，不使用 Wine。请勿在编译中修改脚本或源码。正式发布只使用干净检出的提交；本地开发构建可以包含工作区修改，版本串中的短哈希本身不是源码一致性的证明。

网络来自 [official-pikafish/Networks](https://github.com/official-pikafish/Networks/releases/download/master-net/pikafish.nnue)，锁定 SHA-256 `071aefc0730e124876a97609a4a75624d62fa5d3155858c9646a1a8272e9e458`。Windows 优先取 `src/pikafish.nnue`，Mac 优先取输出目录中的同名文件。可显式指定 `NNUE_FILE=/绝对路径/pikafish.nnue`；不存在或哈希不符即失败。若上游更换权重，不要绕开校验；恢复原文件，或审核许可、两端节点签名并同步更新锁定值。重新分发前需确认权重许可。

## 可选 UCI 扩展 WB_DualPonderV1

仅在握手声明 `option name WB_DualPonderV1 type check default false` 且显式开启该选项及 `Ponder` 后使用。`position` 发送**对手走子前**的完整历史；候选使用小写 UCI 坐标，id 为进程内单调递增的正 uint32，不在换局时复用。标准 `go` / `go ponder` 不受影响。

```text
position startpos
wbponder id 1 primary b2b9 secondary h2h9 movetime 5
info string wbponder id 1 ready primary 6 secondary 2
wbponderhit id 1 branch 2
info string wbponder id 1 selected branch 2
```

示例为 8 线程。两路各自验证天规与终局；共用 TT、常驻线程池与一个计时器，第二路占 `floor(N/4)`。拒绝时返回 `info string wbponder id N rejected 原因`，不启动搜索，也不输出 bestmove。命中第一路用 `branch 1`；标记 `selected branch 2` 之前的进度只属于第一路。错误命中返回 `info string wbponderhit id N rejected 原因`，不改变搜索。未命中用 `stop`，收到唯一的 `bestmove` 后丢弃再重搜；不要在搜索中修改选项。两个平台均运行 `python tests/dual_ponder.py ENGINE` 覆盖普通 UCI、线程重配、禁着、过期指令和取消。

## 可选 UCI 扩展 WB_AtomicMissV1

原生脚本默认使用 [混合 PGO](MIXED-PGO.md)，需 Python 3.8+。普通 `make profile-build` 仍默认为 `bench`。标准 `go ponder movetime` 在命中时若已经耗尽纯步时且选中分支完成首层，可立即收束搜索（FastHit）。不提前截断尚有预算、按钟、节点、定深或无限分析。

`WB_AtomicMissV1` 默认关闭，需与 `Ponder` 一起开启。单路预测与双路共用父局面、完整历史和单调 ID。单路命中仍发送 `ponderhit`。双路命中仍按上节指定分支。仅在收到对应 `ready` 而且实际走子与全部预测不同的情况下发送 `wbmiss`，无需先 `stop`。例如：

```text
position startpos
wbsingle id 2 primary b2b9 go movetime 100
info string wbsingle id 2 ready
wbmiss id 2 actual h2e2 go depth 10
info string wbmiss id 2 ready
```

`go` 后支持正数 `movetime`、`depth`、`nodes`、本方用时及可选的对方用时、增益和剩余步数，或单独 `infinite`。不支持 `searchmoves`、`perft`、重复参数或零值。`wbmiss` 先检查 ID、合法性和 SkyRule，失败返回 `info string wbmiss id N rejected 原因` 并保留原搜索。成功时等待旧线程退出，丢弃旧结果，恢复预测前的计时状态，沿父局面应用实着。只有 `wbmiss ... ready` 之后的 PV 和唯一的 bestmove 属于新局面。未确认时不能直接使用结果。运行 `python tests/atomic_miss.py ENGINE` 验证。

## 发布流程

1. 在 `perf/pluto/m4-profile` 分支把 `[skyrule-trial]` 写入本次推送的最后一条提交说明，即可触发双平台试构建。包名日期取提交日期。无需先合并到默认分支，普通分支推送不执行构建。工作流进入默认分支后，也可在 GitHub 手动运行 `Native SkyRule release`，选择要试跑的分支，输入 `skyrule-YYYY.MM.DD`（例如 `skyrule-2026.12.30`）。以上两种试跑只生成 Actions 制品，不发 Release。
2. 正式发布：确认提交、权重和发布权限，使用未占用的日期标签 `git tag skyrule-YYYY.MM.DD <commit>`，再 `git push origin skyrule-YYYY.MM.DD`。推送标签会自动创建公开或仓库可见的正式 Release，取决于仓库可见性。不要移动已发布标签。建议在 GitHub 保护 `skyrule-*` 标签，只允许可信维护者推送。
3. 两个原生 job 分别构建并执行 `python tests/verify_release.py ENGINE --starts 100 --report FILE`。检查 UCI 启动和退出、1/2/4/8 线程和 16/64/256/512 MiB Hash、切换局面、合法走法、停止搜索、`tests/sky_chase.py` 及 `bench 32 1 13 default depth`（2,538,463 节点）。`--smoke` 或启动次数不足不能用于发布。修改搜索或规则后若节点数有意变化，必须先审核，更新验收脚本、打包脚本、工作台导入器及其测试，不能直接把实测值当期望值。
4. 两端都通过后，Linux 仅做汇总，不执行引擎。`python3 scripts/package-release.py inputs dist skyrule-YYYY.MM.DD`（Python 3.11+）接收 `inputs/macos-arm64/`、`inputs/windows-x86-64-avx2/` 两个原生制品，检查报告、引擎身份、编译参数和文件哈希。输出 `Pikafish-PGO-SkyRule-YYYYMMDD.tar.gz`，含两端引擎、NNUE、验收报告、GPL、作者、同提交源码、复建说明、`build-info.json`、`SHA256SUMS`。源码包复建方法见随包 `SOURCE.md`。单测：`python3 tests/test_package_release.py`。
5. 从可信 Actions 运行摘要记录外层归档哈希和 **SHA256SUMS 文件本身的 SHA-256**。验证归档后解压，在工作台仓库先运行 `node scripts/import-skyrule-release.mjs DIR --sha256 PIN`，检查通过后加 `--apply`，其中 `DIR` 是直接包含 `SHA256SUMS` 的目录，`PIN` 是后者的哈希。复核两端清单、许可、资源映射后再打包。
6. 在两台目标机各用对应版本工作台仓库执行 `node scripts/smoke-skyrule-engine.mjs ENGINE_DIR --starts 100`，`ENGINE_DIR` 指最终安装或解包后的 `engines/pikafish-rules`。在 Mac 上交叉打包 Windows 应用时，不能把 Mac 的打包成功当作 Windows 真机验收。完整流程见工作台 README。

## 节点签名变更

2026-12-31 同网、单线程、macOS arm64 对照：`f7200690` 原版为 2,389,347 节点；只修正移动攻击子持续捉同一子的分类后为 2,284,296。加上将捉计数修正后，49 个局面的定深节点、分数、PV 和最佳着法均与仅改捉子分类的版本一致，PGO 复测相同。两个原生平台仍须各自通过完整验收。

2027-01-01 同网、单线程、macOS arm64 PGO 对照：`83316edd` 为 2,284,296 节点；仅排除应将带杀后为 2,237,449；再修正非帅应将保留捉子次数后为 2,440,046。加入将捉、将杀独立计数及候选走子身份限制后仍为 2,440,046，49 个局面的定深节点、分数、PV 和最佳着法均与应将修正版相同。与 `83316edd` 相比，首个节点差异在第 8 个局面。此对照不代替双平台原生验收。

2027-01-01 同步官方 `fa393787`：同网、单线程 macOS arm64 对照，保留合并后的状态布局、局面复核和天规缓存，但撤回 `407bd37a..fa393787` 中 `movepick.cpp` 与 `search.cpp` 的改动，得到 2,440,046 节点，49 局的末层节点、分数、PV 和最佳着均与 `77df681d` 相同。恢复官方将军排序、深度削减和历史评分等改动后，PGO 构建为 2,538,463 节点，自第 1 局起有差异。

2027-01-01 真根与移将解牵制修正：与 `aae23b19` 同网、单线程 macOS arm64 PGO 对照，49 局的末层节点、分数、PV 和最佳着均未改变，仍为 2,538,463 节点。`tests/sky_chase.py` 另验证三处实走未被禁、两处移将解牵制不会按闲着五次重复判和；这些边界不能靠节点签名验证。

## Windows 默认配置依据

2026-12-30 本机对照：Windows 10 19045、Ryzen 7 5800H、GCC 11.2.0、源码基于 `0617aceb`，仅调整构建流程，使用同一固定 NNUE。各组做 100 次独立进程 UCI 握手与正常退出检查；按 ABCDE、BCDEA、CDEAB 顺序串行轮测，各 3 次单线程 bench。每次均为 2,389,347 节点，五组另均通过多线程、停止搜索和 SkyRule 测试。

| 组 | 架构 | PGO | LTO | 启动 | 中位 NPS | 峰值工作集 MiB |
|---|---|---|---|---:|---:|---:|
| A | AVX2 | 否 | 否 | 100/100 | 941,058 | 153.07 |
| B | AVX2 | 否 | 是 | 100/100 | 963,835 | 152.95 |
| C | AVX2 | 是 | 否 | 100/100 | 972,069 | 152.84 |
| D | AVX2 | 是 | 是 | 100/100 | 1,002,663 | 152.71 |
| E | BMI2 | 是 | 是 | 100/100 | 1,012,435 | 151.61 |

D 比 A 快约 6.55%，E 比 D 高约 0.97%，在这三轮数据中两者性能范围重叠。默认发布 D，避免额外要求 BMI2；这不是其他 CPU 的性能保证。
