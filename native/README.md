# HSGuru 离线自博弈

Linux x86-64 的采样入口使用 C++20 生成配对、模拟对局、搜索、写出并校验轨迹，使用 C++ 和 CUDA 执行推理。构建读取整库 C# 源码，牌表只决定采样分布。采样机无需安装 .NET 或 Python。模型导出、Python 对照测试和 ExIt 训练另行执行。

实测吞吐、搜索预算、独立评测与已知限制见[实验记录](RESULTS.md)。分支分工、训练切分和新实验见[并行实验记录](../docs/experiments/README.md)。

## 整库转译为 C++20

在 Linux x86-64 上使用 .NET SDK 10.0.402（运行时 10.0.13）、Git、CMake、Ninja、Clang 18、binutils-gold、zlib 和 BDWGC 开发包（Ubuntu 的 `libgc-dev`）。首次生成会下载固定版本的 [IL2CXX](https://github.com/shin1m/IL2CXX/tree/26198063207b7120dd8822bbba22fc87bfe2195b)、它锁定的 Recyclone 和 NuGet 依赖。建议为每次构建预留 25 GiB 磁盘空间。并发编译占用较多内存，默认 4 路。

```sh
CC=clang-18 CXX=clang++-18 make -C native cpp
bash native/check_offline.sh native/build/cpp
```

`make -C native check-cpp` 可一次完成生成、编译和对照。生成器从项目的 4 个程序集读取全部业务类型，生成 `HsSim`、`Experiment` 和 `EngineProof`。每次构建写入新的 `native/build/il2cxx.*` 目录，编译成功后 `native/build/cpp` 指向这次的可执行文件。生成目录里的 `compile.sh` 可以单独在无 SDK 的构建机上重编。生成目录含源码、依赖、授权说明和构建缓存，不提交 Git。

构建先把 Git 跟踪的全部 C# 文件与四个项目实际送入编译器的文件比对。没有 Git 元数据的导出目录使用源码树清单。漏项写入生成目录的 `sources/missing`，构建随即失败。

再逐程序集检查 `root` 和 `translated` 日志。生成器核对每个业务类型及其声明的非抽象方法和构造函数。对已确定类型参数的方法，分别统计有 IL 实现和由运行时实现的数量。对每个开放泛型模板，用模块和元数据标记核对已生成的具体实现。除实际调用外，还显式生成通用的抽取、洗牌、缓存和区域遍历方法。缺失类型、漏译方法或模板没有任何具体实现都会导致生成失败。生成器还会拒绝 IL2CXX 的 `NotImplementedException` 占位实现，检查范围包括三个程序引入的基础库方法。

同一库会出现在多个程序里，统计整库类型和模板时只计一次。各程序的具体泛型实例集合可能不同。这项检查保证每个模板至少有一个实例，未枚举任意外部类型组合。实际行为还要通过对照测试验证。

C++ 版本使用 [BDWGC](https://www.hboehm.info/gc/) 管理内存，沿用 Recyclone 的引用槽布局。[gc_engine.h](il2cxx/gc_engine.h) 负责线程注册、静态根、终结器和小对象批量分配。构建仍以现有 C# 源码为输入，并静态链接 .NET 发布的 POSIX、国际化、加密和压缩等原生 C 库。运行机需要 libgc、ICU 和 OpenSSL，采样不需要 CLR、JIT、.NET GC 或 Python 解释器。生成器对反射、开放泛型、事件、委托、快照和序列化的适配见 [engine.patch](il2cxx/engine.patch)。

## 在没有 .NET SDK 的机器上重编

从已完成转译的 Git 工作树打包。三份程序的 C++ 源码、四个 Linux x86-64 原生静态库、授权文件、公开数据和采样工具随包带走。EngineProof 的压缩接口直接链接系统 zlib。导出的模型和第三方系统依赖单独准备。解包后可直接按[独立包运行说明](il2cxx/README.md)编译。

```sh
bash native/il2cxx/bundle.sh > HearthPilot-cpp.tar.gz
mkdir HearthPilot-cpp
tar -xzf HearthPilot-cpp.tar.gz -C HearthPilot-cpp
cd HearthPilot-cpp
CC=clang-18 CXX=clang++-18 make -C native cpp
```

解包目录会直接调用根目录的 `compile.sh`。也可在原工作树指定 `CPP_SOURCE=/绝对路径/HearthPilot-cpp` 复用这份源码。上面的 `cpp` 编译模拟器、搜索和验证程序。有 CUDA 和 LibTorch 的目标机可将最后一行的 `cpp` 目标换为 `sampler` 同时编译配对、推理和校验工具。包内不含 C#、托管程序集、Python 脚本或模型。可以直接运行以下离线检查。

```sh
native/build/cpp/Experiment client-wire-verify
native/build/cpp/Experiment autostone-beam-ev-verify
native/build/cpp/EngineProof --runtime-only
```

`EngineProof --untouchable-only` 和 `--reprint-identity-only` 要扫描原始 C#，请在对应 Git 工作树的 `fasterstone/` 下启动这份二进制。与普通版进行整库比较时，在已编译普通版的仓库根目录运行 `bash native/check_offline.sh /绝对路径/HearthPilot-cpp/bin`。

## 一次运行配对、采样和校验

在仓库根目录执行。除了上述构建依赖，还需要 simdjson 开发包（Ubuntu 的 `libsimdjson-dev`），以及[导出和对照](#导出和对照)中配置的 `LIBTORCH`、CUDA Toolkit 和 `policy.pt`。首次可直接用 `sampler` 构建全部采样程序。已用 `cpp` 或 `check-cpp` 完成转译时，只需构建后三个工具。

```sh
CC=clang-18 CXX=clang++-18 make -C native sampler
# 已有 native/build/cpp 时执行这条增量构建命令
make -C native build/matchups build/policy_server build/check_matchups
mkdir -p data
bash native/sample.sh native/build/policy/policy.pt data/r12a-7010000 100 7010000 256
```

后五个数依次为热门牌组数、起始种子、种子数、进程数、每进程并发。后两个数可省略，默认 8 个进程、每进程 6 路，进程数最多为种子数。把 `100` 换成 `10` 即可从前十抽牌。示例的 256 个种子生成 512 局，每对交换先后手。输出目录必须是新目录。

脚本启动专用的本机推理服务，预热两局，再用双方同权重、Gumbel K16、`group_k=1` 采样。它保留排表 `plan.json`、分片 `rollout-*.jsonl` 和日志。计时文件 `elapsed` 以秒为单位，从启动分片进程计至全部写完。用 `check_matchups PLAN --training 分片...` 校验后输出 `checked.json`，命令成功后再把分片交给训练。退出时关闭本次启动的服务。

正式采样的 `--training` 还逐局检查双座位开局、回合末状态、事件和游标、状态向量、组件、动作、旧策略估计及两类私有辅助标签。它检查格式和引用范围，无法证明动作符合游戏规则。旧数据和无私有标签的冷启动轨迹省略该选项，仍校验配对、选择下标和搜索统计。

AutoStone 的采样、对战、搜索与实况编码都将 `Dense128[84:89]` 置零。跟踪卡牌穿过隐藏牌库后的实体编号可能透露手牌身份，见[实况与轨迹对照](../docs/experiments/model.md)。保留向量维度、公开手牌张数、其余时间特征和训练标签。采样和对战脚本要求每个分片确认使用新编码，`--training` 还会拒绝这五列非零的样本。旧客户端需重新构建。以旧轨迹训练时，即使输入已屏蔽，搜索目标仍可能受原特征影响，不作严格公平实验。

K16 指常规预算 `rollout_k=16`。原搜索器在可能当回合获胜时会把预算提高到 `lethal_k=64`。这一逻辑在 `lethal_ms=0` 时仍然生效。搜索也可能提前结束。`checked.json` 中的 `search_steps` 统计至少有一次搜索访问的多动作决策，`search_visits` 累加这些决策实际记录的访问次数。存在零访问的多动作决策时，另列 `zero_visit_steps`。

分机部署时，采样目录只需保留 `native/sample.sh`、热门牌组 TSV、`native/build/{matchups,check_matchups,policy_server,cpp/Experiment}` 和 `exp/standard-decks-v3722.json`（预热用）。复制时跟随 `build/cpp` 符号链接。另备导出模型和动态库，包括 LibTorch、CUDA、simdjson、libgc、ICU 和 OpenSSL。用 `ldd` 检查目标机上的链接路径。

### 可选的逐局 zstd 压缩

Linux 上安装 libzstd 开发包后可单独构建压缩校验器。原命令继续写普通 JSONL。压缩采样会直接写入临时分片，全部回读并逐局校验通过后才生成 `rollout-*.jsonl.zst` 和 `checked.json`。计时包含压缩写出，预热和事后校验另计。失败时不要训练临时文件，管道没有未压缩副本。双模型评测沿用原格式。

```sh
make -C native build/check_matchups_zstd
bash native/sample.sh --zstd native/build/policy/policy.pt data/compressed-7010000 100 7010000 256
run=data/compressed-7010000
native/build/check_matchups_zstd "$run/plan.json" --training "$run"/rollout-*.jsonl.zst
uv run --with backports.zstd exp/check_matchups.py "$run/plan.json" "$run"/rollout-*.jsonl.zst
```

每个标准 zstd 帧只存一局，可以用 `zstd -dc` 还原。Python 3.14 起可用标准库，较早版本读取压缩分片需 `backports.zstd`。使用现有训练环境时可用 `uv run --active --with backports.zstd python` 运行相同命令。离线 ExIt、蒸馏、价值和分支训练按压缩文件的字节偏移随机读回单局。不要将多局合成一个 zstd 帧。格式、随机回读和速度见[压缩实验](../docs/experiments/perf.md)。

在训练机复核新版完整训练批时，用采样前留存的公开候选 JSON（牌组标签映射到代码）作为 `$population`。普通组为整个公开池，聚类留出组为排除留出构筑后的公开池。不要用实战排表反推候选。

```sh
uv run --active --with backports.zstd python exp/audit_training.py "$run" --population "$population" --workers 4
```

这一步按 `sample.sh` 的种子范围读每个分片，同时复核 `checked.json`、训练标签、双方可见事件、手牌年龄、公开出牌与构筑后验。校验失败或 `privacy.violations` 非空时返回非零。`privacy.review` 另列需调查的样本，尤其要用 `exp/decision_probe_own_deck.py` 排查已知余牌超额。验证过程可以读取事后标签，模型输入禁止引用。复核耗时不计入采样。

仅对 `sample.sh` 默认的单世界 `q_agg=max`、K16/K64、无时限、无计划复用的双座训练片，可用以下命令一次完成上面的检查和逐根核对。需要保留逐根拒绝日志。旧批次、双模型对战和含额外补招或重排的诊断配置沿用各自的原检查。

```sh
uv run --active --with backports.zstd python exp/audit_training.py "$run" --population "$population" --workers 4 --default-search
```

`--default-search` 包含 `--roots`。`other.default_search_steps` 统计所有多动作步骤，含零访问回退。只要有访问，实选动作就必须有访问，采集噪声允许它的 Q 低于最高分。所有 Q 都应在 [−12, 12] 内，未访问动作填截断后的根估值。总访问不能超过 64。有访问且总数既非 16 也非 64 的步骤须有对应拒绝记录或实选 Q 为 12。此检查不能重建搜索树或证明分数正确。

对本脚本的 K16/K64 采样，`other.at16` 和 `other.at64` 统计实际访问次数恰好等于两档预算的决策。其余有访问的决策中，少于 64 次且至少一个已访问动作的 Q 达到上限 12 时计入 `other.other_q12`。这与提前获胜相容，不能凭截断分数确认胜因。剩下的决策按种子、主座和从零开始的步号列入 `unusual_visits`，便于排查部分模拟路径中断。以上四类之和应等于 `search_steps`，零访问仍单列。诊断不改写轨迹或筛掉对局。

当回合末余牌比下一条对座标签多时，可用同版本引擎复放原局。以下命令把含差异的对局各选一次。JSONL 含事后标签，只留在实验目录。若原采集指定了公开候选，应传入同一文件。

```sh
uv run --active --with backports.zstd python exp/decision_probe_own_deck.py "$run"/rollout-*.jsonl.zst \
    --details "$run/review.csv" --replay "$run/review.jsonl"
if test -s "$run/review.jsonl"; then
    set -- matchups="$run/plan.json" in="$run/review.jsonl"
    if test -f "$run/population.json"; then set -- "$@" population="$run/population.json"; fi
    dotnet exp/bin/Release/net10.0/Experiment.dll autostone-replay-verify "$@"
fi
```

复放要求完整双座自博弈记录。旧轨迹没有记录换牌动作，程序遍历合法组合，核对两座开局、逐步编码、合法动作次序、选择、可用标签、回合末、双方事件和终局。只有找到一致的路径，且每个回合末的已知数量都不超过复放局面的对应数量，才输出通过。`aliases` 统计需要按伪装前的可见卡号才能对齐的张数，同一张牌可能跨回合重复计数。复放不执行模型和搜索，不能用来证明搜索分数正确或唯一确定原换牌。

诊断 `audit_training.py` 报告的 `unvisited` 时，按种子、主座和组号取出对应原局，传给同一命令并加 `verify_unvisited=1`。每个多动作步骤必须有完整的访问向量。对零访问步骤，按 Gumbel 的两个世界种子从当时的可见观察分别构建根，独立尝试每个合法首步。成功的 `PROBE` 行逐局给出根数和动作尝试总数，检查时应核对根数与审计结果一致。首个失败报告局号、步下标、世界和动作下标，从零起算。此项不运行神经网络、不复现后续选路，两个世界均检查也不表示采样器一定使用了第二世界。

对 `unusual_visits` 中的原局使用 `verify_unusual=1`。程序按上述 K16/K64 口径从访问向量及 Q 分数重新定位待查步骤，逐局报告 `unusual`。同时传入 `verify_unvisited=1` 可以分别核对两类根数，`attempts` 为合计首步次数。原局、牌表、候选池必须与采集时相同。其他搜索预算不适用这项分类。

采集和对战的标准错误流中，`GUMBEL_REJECT` 逐局报告 Gumbel 创建模拟世界或应用动作失败的次数，即使同一根的其他路径已找到赢法。按 `seed`、主座 `primary`、`group` 和对战方向定位。首个失败的 `actor` 是行动座，`cursor` 是该座事件数，`recorded` 是已记录的步骤数，仅在完整双座自博弈时等于待查步下标。动作的 `root` 和 `depth` 从零计，创建世界失败时均为 −1。该日志不进入训练输入，仅统计主搜索的这两个位置。旧包没有此日志，不能根据空日志推断零失败。

## 在现有训练和评测脚本里使用 C++

Python 训练器、评测脚本、回合样本生成器和顾问桥接程序优先使用 `native/build/cpp/Experiment`。缺少该文件时沿用各脚本原有的 DLL 路径。可以用 `--worker` 显式指定原生程序或托管程序集。旧的 `lab.py`、`meta_driver.py`、`rerank_driver.py` 和 V7 PPO 仍使用参数名 `--dll`，同样支持这两种文件。只有传入 DLL 时才会启动 dotnet。旧的客户端配置若写死了 DLL，请删除 `--worker` 和对应路径，或改成相对于 `backend_cwd` 的原生程序路径。

在仓库根目录可运行下列对照。Python 训练、评测和桥接仍要安装各自的依赖。独立采样请用上面的 `native/sample.sh`。

```sh
node exp/tests/autostone-protocol-smoke.cjs --worker native/build/cpp/Experiment --offline-json
uv run --active python exp/lab.py play --dll native/build/cpp/Experiment --first 8200000 --seeds 2 --out data/lab-cpp
```

仅在对照 Python 服务时，可用 `uv run --active python exp/autostone_native_validate.py --build` 编译可选的 C 扩展，验证协议帧和 GPU 输入打包。支持 Linux 和 Windows 的 x86-64、CPython 3.10 及以上的常规 GIL 构建，需 GCC、Python 开发头文件和 NumPy。产物只放在本地 `__pycache__`，原生采样器不使用该扩展。

### 复现旧对手和双层搜索测试

旧测试从 `exp/runs` 读取 Meta、Transformer、UniStone 和牌组计划。没有旧权重时，可以在隔离副本里用当前训练器生成固定种子的微型模型。以下命令从已构建好原生程序的仓库根目录执行，使用已激活的 Python 测试环境。生成器拒绝覆盖已有目录。生成的随机权重仅供接口测试，不能用于训练、胜率评测或正式采样。

```sh
(
  set -eu
  testdir=$(mktemp -d)
  echo "$testdir"
  git archive HEAD | tar -x -C "$testdir"
  ln -s "$PWD/native/build" "$testdir/native/build"
  cd "$testdir"
  uv run --active python exp/make_test_fixtures.py exp/runs
  uv run --active python exp/autostone_native_validate.py --build
  AUTOSTONE_TEST_SYNTHETIC=1 uv run --active python -m pytest -q -rs exp client/tests native/test_matchups.py
  node exp/tests/autostone-protocol-smoke.cjs --worker native/build/cpp/Experiment --opponents
  (cd exp && ../native/build/cpp/Experiment autostone-two-layer-verify)
)
```

## NativeAOT 对照构建

在仓库根目录执行。构建机需要 .NET 10 SDK、Clang、zlib 开发包和 C++20 编译器。轨迹校验器使用 simdjson（Ubuntu 的 `libsimdjson-dev`）。若系统只有版本化的 Clang 命令，在 make 参数中加上 `AOT_CC=clang-18`。

```sh
make -C native offline build/matchups build/check_matchups
uv run exp/test_check_matchups.py
make -C native check-offline
```

`offline` 将 `Experiment`、`HsSim`、`EngineProof` 和验证用的事件记录放在 `native/build/offline/`。这一版包含 .NET 运行时组件和 GC，保留作对照。只需构建时可以跳过 `check-offline`。

`check-offline` 构建普通版作对照。先验证离线顾问快照、搜索和隐藏信息隔离，再逐字节比较卡牌表、候选动作和渲染结果、离线随机池、八组对战的动作记录、每步随机数状态及终局与历史摘要。导出路径含中文、空格和一个补充平面字符。最后跑命令行参数、多播委托、枚举、克隆、事件、圣盾、剧毒、目标选择、成就历史、随机池决策、快照类型编号、跨进程还原和全标准卡回归。候选动作使用固定评估器，无需 GPU。这项检查不计入神经搜索吞吐。

两套对照入口都运行跨职业检查、回溯测试、`--decisions-only --full` 和 `--snapshot-only --full`。单独执行后两项时可以去掉 `--full` 做短测。

`Experiment client-wire-verify` 在回环地址运行推理协议和缓存测试。原来的 `dotnet run --file tests/r11-speed-client/ClientWireTest.cs -- exp/bin/Release/net10.0/Experiment.dll` 命令仍可检查外部程序集。`EngineProof --shared-fixtures-only` 从 `fasterstone/` 运行，验证共享测试辅助代码。`EngineProof --il-calls <EngineProof.dll>` 把对照程序集当作二进制数据，读取其中的方法调用目标。采样无需携带该文件。

模拟使用独立临时目录，失败时打印路径并保留对照文件。固定种子测试需要旧版随机池。仓库本地缺少该文件时，脚本通过 curl 从 [SoloStone 固定版本](https://github.com/KeyStarr/SoloStone/tree/8f586547d7b5050a39c3f19c9685c47c98913b07/tests/goldens/pools) 读取并校验 SHA-256。离线时可提前将脚本中指定的 XML 放在 `fasterstone/tests/goldens/pools/`。训练和采样都不需要下载这份历史文件。

`check_offline.sh` 还会在 `exp/` 下对照两端的旧录制、对手手牌、兄弟分支、全库卡牌定义和反射字段。旧录制用仓库自带的 `exp/tests/goldens/pools/0ffc8594…xml`，与前述固定种子池不同。全库定义可往返只说明快照编码一致，其中也包含尚未实现效果的卡。

需要逐组排查时，在完成构建后运行 `bash native/check_proofs.sh /path/to/SoloStone native/build/cpp`。第一个参数是上述固定版本的根目录，需包含 `tests/goldens`、`tests/fixtures` 和 `tests/transport-invariants/replays`。脚本自动收集 `--*-only` 和 `GroupProof` 入口，另测回放工具、待选项、跨职业和四组 `--full`。两版各自在临时副本中运行，保存标准输出、错误和退出码。除三种耗时字段外逐字节比较标准输出。任一版失败或输出不同，脚本汇总后返回非零，包括旧回放与本分支不兼容和缺少私有客户端文件的情况。

`check_offline.sh` 和 `check_proofs.sh` 还检查原生程序的标准错误。转译器找不到构造函数、特性、字段、方法或属性的反射元数据时，查询可能返回空列表。即使程序以 0 退出且标准输出相同，这类提示也会让检查失败。

## 生成配对

在仓库根目录执行。配对器本身只依赖 C++20。

```sh
make -C native build/matchups
uv run native/test_matchups.py
native/build/matchups native/hsguru-37.2.2-20261214.tsv 100 7010000 256 > native/build/plan.json
```

[HSGuru 原榜单](https://www.hsguru.com/decks?archetype=any&exclude_bugged_sources=yes&format=2&limit=100&min_games=50&opponent_class=any&order_by=total&period=patch_37.2.2&player_has_coin=any&rank=diamond_to_legend&region[]=AM&region[]=EU&region[]=CN&region[]=unknown&region[]=AP&view_mode=grid)按标准模式 37.2.2、钻石至传说、各地区、至少 50 局、历史对局量降序筛选。仓库保存 2026-12-14 的前 100 套牌表，共 25 个流派、11 个职业。可将 `100` 换为 `10`。

后两个参数指定起始种子和种子数。每个种子以各半概率选择一种抽样方式，按对局量加权，或均匀抽流派后在流派内均匀抽牌表。双方按选中的方式独立抽取，允许镜像。每对牌表交换先后手各打一局，256 个种子共 512 局。重复生成和切片不改变牌表配对。

### 固定我方牌组与外部牌组池

`native/fixed_primary_plan.py` 从单个 JSON 牌组池（名称 -> 卡组码，独立使用不混池）生成固定我方牌组的排表和公开候选牌池。每个种子两局交换先后手，`Pairs` 每对为 `[0, 对手]`。对手在 ExIt 验证切分（`Seed % 10 == 0`）和训练切分内分别均匀平衡，并保持整个种子范围均衡。牌池中与我方同卡组码的镜像对手映射为 `[0, 0]`；`Decks` 和公开候选池只保留唯一卡组码。

```sh
python3 native/fixed_primary_plan.py --pool POOL.json --primary 备阵战士 \
    --first 11200000 --seeds 256 --plan plan.json --population population.json
```

脚本打印各切分覆盖、最小/最大次数和验证集未覆盖对手等 JSON 摘要，并用现有排表解析器校验输出。下面 256 个种子（512 局）只用于冒烟；正式批次使用对应的扩大排表。采样时用 `--plan` 直接消费排表（不需要 TOP，也不运行 `matchups`；`native/plan_info.py` 复用 `exp/deck_pool.py` 校验排表和卡组码，并把同一份快照写入运行目录，因此该模式需要 `python3` 与仓库内的 `exp/`、`fasterstone/facts/`；默认 Top100 路径不变）。`POLICY.pt` 必须是与严格训练/审计同口径导出的严格 R12a（`exp/export_native_policy.py ... --mask-hand-age`，且 `vocab.json` 中 `mask_hand_age=true`）；通用旧包 `native/build/policy/policy.pt` 未按该口径导出时不能混用：

```sh
bash native/sample.sh --population population.json --plan plan.json \
    native/build/policy-r12a/policy.pt data/run-11200000-smoke 8 9
```

`--plan` 只用于单模型采样。固定我方牌组的双模型评测按[独立评测](#独立评测)手动运行 `autostone-duel`：候选与基线各自驾驶排表第一副牌，对位同一冻结对手模型，同一排表交换先后手。

## 导出和对照

在 Linux 上准备支持 BF16 的 CUDA GPU、CUDA Toolkit、.NET 10 SDK 和已激活的 uv 虚拟环境。使用和驱动匹配的 CUDA 版 PyTorch，并安装 [requirements.txt](../requirements.txt) 中的依赖。实测环境使用 GCC 13.3、CUDA 12.8 和 PyTorch 2.11.0+cu128。默认 `CUDA_HOME=/usr/local/cuda`。

准备已校验的 R12a 权重和一份自博弈轨迹。首次运行可按[主说明](../README.md#模型与自博弈)用 Python 服务生成 `data/rollouts/rollout-0.jsonl`。导出至少需要 8 个多动作决策，建议保留 512 个以上供不同批次对照。检查点和轨迹都应来自可信来源。

```sh
export LIBTORCH=$(uv run --active python -c 'from pathlib import Path; import torch; print(Path(torch.__file__).parent)')
export OMP_NUM_THREADS=1
make -C native build/policy_server build/policy_bench
ckpt=checkpoints/hearthpilot-r12a-eotv3-mild-18k.pt
sample=data/rollouts/rollout-0.jsonl
uv run --active python exp/export_native_policy.py "$ckpt" "$sample" native/build/policy
native/build/policy_bench native/build/policy/policy.pt native/build/policy/batch-*.pt
uv run --active python exp/test_native_server.py native/build/policy_server native/build/policy/policy.pt "$ckpt" "$sample"
```

`policy_bench` 用轨迹前缀做固定输入回放，单位是模型输入行/秒。`test_native_server.py` 启动临时服务，用相同输入和批次与原版快速服务逐字节比对，再测并发请求与坏帧恢复。

服务支持 V3 架构、128/44/6 维协议、最多 256 条事件，以及关闭掩码或使用回合结束掩码 v1 至 v3。把 `ckpt` 换成 `checkpoints/hearthpilot-v6-3722-baseline.pt` 或 `checkpoints/hearthpilot-r12-eotv3-18k.pt` 并使用独立输出目录，即可导出配套的 V6 或 R12。服务按权重读取历史模式。

- R12a 和 R12 的旧包使用 `none`。不带牌组上下文、无历史、屏蔽手牌年龄且启用第 3 版回合末掩码时，新导出的 `preprocess` 使用 `none_v2`，词表中的 `history_mode` 仍是 `none`。静态权重允许客户端缓存策略，单独估值仍须发送事件。旧包按末条事件判定回合结束，新包跳过结算追加的连续爆牌再判定。分组估值继续按位置处理。
- 超出 CUDA 图范围的批次及需要消除 BF16 近分歧义的行按原尺寸在独立 CUDA 流执行。已完成的其他连接可以先收到结果。每条连接按请求顺序返回完整的一帧。
- V6 使用 `full`。导出和推理均按当前玩家的事件游标截取历史。策略和估值分开合批，若前两名分数接近，按原始批次尺寸重算整批，保留 BF16 舍入顺序。
- `prev_turns` 模式截到上一个对手回合，按实际长度推理。
- 多牌组学生使用 `deck_v1` 和显式的 `use_deck_context=true`。客户端只向该模型发送当前行动者的起始牌表和公开前缀计数，换牌、搜索分支和缓存键同步更新。没有本人起始牌表时拒绝使用。服务按批去重牌表，保留实际集合尺寸和事件游标。单行策略、批量估值和批量策略分别用 `0x81`、`0x82`、`0x83`。协议与权重不匹配会报错。新旧服务的操作码不同，使用该模型需重新转译客户端并重编服务。
- E1 用 `deck_v2`、`history_mode=public` 和 `public_history=public_counts/recent/turns/decay`。操作码和帧布局与 `deck_v1` 相同。客户端不启用省略历史的策略缓存，按行动方视角先只保留类型 1、2、3、4、6、7、9、13，再发送最后 256 条。32 维累计计数覆盖完整可见前缀。来源、目标、差分、目标侧和回合内步骤必须为零。服务拒绝未遮挡、类型越界、历史缺失和计数不符的帧。超过 256 条时，服务只能验证窗口长度和各类累计计数的下界。`ev_meta` 仅保留事件类型、是否己方和回合，按批内最大长度左对齐、右补零，`ev_lengths` 记录各行长度。换牌允许零计数的空历史。单独估值仍跳过结尾的爆牌，把己方结束回合作为回合末标记。

每个多牌组服务实例缓存最多 64 MiB 的静态编码张量。缓存键包括完整起始牌组、批内不同牌组数量和最大牌组宽度。任一牌组未命中时，按原维度计算整批。更换服务实例后重新编码。事件计数和动态剩余牌库每次照常输入。

对照多牌组策略时，示例分片同目录须有对应的 `plan.json`。先按上文导出，启动 `native/build/policy_server` 并取得其 `READY` 端口，再运行下面的命令。详情见[输入约定和训练结果](../docs/experiments/model.md)。

```sh
uv run --active python exp/check_multideck_policy.py "$ckpt" native/build/policy/policy.pt \
  "$sample" data/deck-check --device cuda --port "$port"
```

分组估值按位置区分起始局面和回合末候选，合批时保留它们的对应关系。新版服务可以加载前一版导出的 R12a。请用新版服务运行新导出的文件。

### 固定请求的原生服务基准

在已有 GPU 时段的训练机、仓库根目录运行。使用同一份已校验的逐局 zstd 或 JSONL 分片和同目录的 `plan.json`。模型参数为名称和导出的 `policy.pt`，可以按现有候选增减。服务进程逐个启动，Python 只构造请求及测量本机 TCP 往返。

```sh
uv run --active python native/bench_policy_service.py native/build/policy_server "$shard" \
  "V3=$v3" "C=$c" "D1=$d1" "D2=$d2" "V4-S=$v4" --warmup 6 --repeat 100 > "$out/service.jsonl"
```

选模期间追加 `--data-index "$index"`，使用同一批训练索引。工具会核对分片和排表，按训练偏移读取，排除普通验证及额外构筑留出，输出 `training_only=true` 和实际入选的种子、座位。省略索引时仍按原分片顺序取样，可能包含留出局。两种方式都要求凑齐各 256 个真实多动作状态和回合末状态。

改动服务时追加 `--reference "$baseline_server"`，先用相同导出包在旧服务生成期望响应并关闭旧进程。省略时只验证本服务重复请求的一致性。各批先预热再计时，每帧对照全部输出，校验行数、合法动作数和有限值。失败返回非零，按模型已完成的行会保留。两种对照都不能替代上文的训练前向和导出核对。

每个批量的 `inputs` 按发送的两组输入分别列出计时样本数、往返 P50/P95/P99、有效动作总数和各字段的最大行宽 `wire_widths`。后者按发送前的编码统计，`ev_meta` 是线上事件窗口长度，`act_info` 是单行最大动作数。图分桶和预处理可能改变服务内的张量形状。原合并分位数和吞吐仍使用全部计时样本。

追加 `--batch-drift` 可在计时后用相同的 256 条策略和 256 条估值分别测单行、8、32、128、256 行，再把整批逆序送入服务并按原顺序比较。报告 `batch_drift` 中的价值差使用原始 logit，策略 KL 从单行分布算到批量分布，首选按原动作顺序解平分。逆序项以正序整批为参照。跨批量差异只报告，使用 `--reference` 时同形状同顺序的回包仍须逐字节一致。进程显存抽样含复核请求。

固定形状的 `deck_v1` 请求可按需设置 `HEARTHPILOT_DECK_GRAPHS=1`，默认关闭。R12a 与 E1 不受此选项影响。以同一个服务程序分别关闭、开启开关作逐帧对照，参考端始终关闭。

```sh
svc=native/build/policy_server
HEARTHPILOT_DECK_GRAPHS=1 uv run --active python native/bench_policy_service.py "$svc" "$shard" \
  "V4-S=$v4" --reference "$svc" --warmup 12 --repeat 100 > "$out/deck-graphs.jsonl"
```

录图要求此前 8 批中至少 4 批的行数、牌库、对手公开出牌、实体、动作、去重后起始牌组数量和宽度都相同。只用实际请求预热。每批照常更新静态牌表表示、行索引和动态特征，保持原始尺寸。每服务最多 24 个图，牌表等宽度限制为 64，行数乘最大宽度累计不超过 65,536。此限制不直接等于显存上限。基准中的 `requested_deck_graphs` 表示请求开启，实际命中看 `graphs` 和 `measured.fallback`。真实搜索的形状可能很少重复，见[固定形状与实际形状的区别](../docs/experiments/perf.md#2026-12-15--多牌组固定形状的-cuda-图)。

多牌组扁平动作头和动作查询头（`flat`、`query`）都能通过 `flat_v1` 把重复动作计数和公开历史摘要移到原生服务端。动作查询本身仍在模型中计算。`--prepared` 保留普通方法，另附预处理方法。服务默认关闭预处理。下面的 E1 示例用同一导出包在关闭和开启时对照。

```sh
uv run --active python exp/export_native_policy.py "$ckpt" "$shard" "$out/recent" \
  --device cuda --expect-student multideck --expect-action-head flat --expect-public-history recent --prepared
HEARTHPILOT_DECK_PREP=1 uv run --active python native/bench_policy_service.py "$svc" "$shard" \
  "E1=$out/recent/policy.pt" --reference "$svc" --warmup 12 --repeat 50 > "$out/recent.jsonl"
```

`metadata.prepared` 记录包内能力声明，`requested_deck_prep` 记录服务开关。启动时服务向标准错误写实际选用的模式，查询 `stats` 时另写累计预处理行数 `Deck prepared rows`。`fallback` 仍统计未使用图的行，不能据此推断预处理行数。对照服务始终关闭两项开关。

`deck_v1` 支持 `counts` 并可同时开启原尺寸图。`deck_v2` 支持 `public_counts`、`recent`、`turns` 和 `decay`，照常校验完整帧，不录图。旧包、不支持的模型、缺少方法或声明不匹配时走普通方法。任一行超过 256 个动作、动作标志不是 0 或 1、衰减窗口含超过 45 个结束回合事件时，整批按原形状走普通方法，跳过预处理图。R12a 不启用该路径。

每模型一行 JSON。核对服务返回的元数据与导出包 `vocab.json` 完全相同后，在 `metadata` 中列出 `history_mode`、`public_history`、`token_init`、`action_head` 和 `resource_encoder`。未声明的字段为 `null`，旧包可能缺少区分 D1 和 C 的信息。模型名只作标签。

策略和回合末估值各取 256 条真实输入，按分片顺序每局最多各取 8 条，批量 1、8、32、128、256，交替发送前端顺序和末端逆序两组。单行策略走根请求，多行策略按固定权重客户端的批量格式发送。若声明公开历史，额外核对包内 `preprocess` 使用 `deck_v2`。输入统一屏蔽手牌年龄，`source_age_nonzero` 为采样到的原始非零行数，不能单凭零值确定采集版本。显存为每 100 毫秒按服务 PID 采样的峰值。各批报告请求字节、延时分位、总往返秒数与行/秒、图缓存数、服务统计增量，以及起始牌表、剩余牌库和完整输入的不同条数。不同条数仅说明可复用程度。这里不含搜索、并发排队或完整写盘。

## 手动运行服务、采样和训练

```sh
native/build/policy_server native/build/policy/policy.pt
```

服务仅监听本机，输出 `READY 端口号`。固定权重占用槽位 0，可查询 `vocab`、`stats`，支持单步、批量估值和批量策略。切换权重时启动独立进程。用 Ctrl+C 结束进程。

重新导出旧版 `policy.pt` 可启用检查点自带的 Delta 候选估值（操作码 4）。同时具有 Clock 头的检查点还可返回双方预计获胜回合和胜率估计（操作码 5）。`vocab` 响应的 `has_delta_head`、`has_clock_head` 标明可用接口。仓库配套的 R12a 使用第二版 Delta 交叉注意力，没有 Clock 头。

在另一个终端从仓库根目录执行，将 `port` 设成实际端口。先预热两局，再计时采样进程启动到轨迹落盘。校验通过后才能按有效局数折算每小时吞吐。

```sh
printf 'R12a 端口号 '
read -r port
export AUTOSTONE_BENCH_CLIENT_CACHE=1
mkdir -p data
run=$(mktemp -d "$PWD/data/run-XXXXXXXX")
engine=native/build/cpp/Experiment
model=gpu:127.0.0.1:$port/0
"$engine" autostone-rollout model="$model" opp_model=self search_mode=gumbel rollout_k=16 group_k=1 \
    decks=exp/standard-decks-v3722.json first=6809998 seeds=1 workers=2 out="$run/warm.jsonl"
time "$engine" autostone-rollout model="$model" opp_model=self search_mode=gumbel rollout_k=16 group_k=1 \
    matchups=native/build/plan.json workers=6 out="$run/rollout-0.jsonl"
native/build/check_matchups native/build/plan.json "$run"/rollout-*.jsonl
```

`matchups` 自带牌库，不能与 `decks` 或 `primary_deck(s)` 同用。可以传 `first` 和 `seeds` 切分范围，分片分别写入 `rollout-0.jsonl`、`rollout-1.jsonl` 等。检查器会核对标签、种子、座次、分组、动作下标和双方的搜索访问量。改变 `group_k` 时，检查器也要传对应的 `--group-k`。异步合批、BF16 舍入和缓存会影响具体决策，相同排表不保证轨迹逐步相同。

以下只训练刚验证过的分片。离线训练器收集 `rollout-*.jsonl` 和 `sibling-*.jsonl` 及其 `.zst` 形式，跳过 `warm.jsonl`，拒绝同目录同名分片同时保留两种格式。同一排表的不同性能测试不要混在一起训练。复现公平监督对照 A′ 时在下面训练命令中加入 `--no-omniscient-critic`，其余参数不变。

`delta-ft` 的默认种子为 42，其他模式为 17。`bc`、`value-ft` 和 `delta-ft` 默认每批 8 局，GRPO、PPO 和 ExIt 默认每批 2 局。修复子命令共享默认值的问题前，所有模式实际都默认用种子 42、每批 8 局。复跑旧实验时请显式保留当时的参数。下面的命令沿用 4,096 局实验的种子和批量。

```sh
uv run --active python exp/train_autostone.py exit --init checkpoints/hearthpilot-r12a-eotv3-mild-18k.pt \
    --offline-dirs "$run" --out "$run/train" --device cuda --bf16 --update-epochs 1 --batch-games 4 --seed 42 \
    --lr 0.000003 --mask-eot-dead-features --eot-mask-version 3
```

## 独立评测

### 用两套已导出的权重评测

在仓库根目录运行。第一份权重是待评测的候选，第二份是基线。输出目录必须是新目录。其余参数与采样相同，使用未参与训练的新种子。

```sh
bash native/sample.sh --duel candidate.pt r12a.pt data/compare-8740000 100 8740000 512 12 4
```

仅 `--duel` 可在每进程并发数后追加评测牌池 TSV 路径，TOP 需与所选范围匹配。参见[未见牌表和流派留出](../docs/experiments/README.md#2026-12-15--独立留出方案)。

脚本启动两个本机 C++ 推理服务，先用区间外的一个种子预热。四局预热单独校验并存放在 `warm/`，不进入评测。每个种子抽取一对牌组。第一轮由候选持第一副牌，第二轮由基线持第一副牌，两轮各交换一次先后手。上例 512 个种子共 2,048 局。使用 Gumbel K16，可能当回合获胜时提高到 K64，`lethal_ms=0`、`mull_draws=4`、`plan_reuse=1`。评测允许复用回合计划，输出对战摘要。评测数据不送入训练，不统计为完整轨迹的采样吞吐。

两端就绪后，`--duel` 在预热前写入一次 `duel-run.tsv`。这是无表头的两列 UTF-8 表，按 `dict(csv.reader(f, dialect="excel-tab"))` 读取，打开文件时设 `newline=""`。跨批比较先核对以下字段。

- `candidate`、`baseline`、`engine`、`policy_server` 保存解析符号链接后的绝对路径。用 `candidate_port`、`baseline_port` 对照 `server.log`、`baseline.log` 中的 `READY`，两个服务各用槽位 0。`primary.model` 和 `primary.opp_model` 分别为候选与基线，`opponent` 轮对调。候选座位依次为 `Seat` 和 `3 - Seat`。`mulligan_only=1` 时这一方向只适用于换牌。
- `first`、`seeds`、`shards`、`workers` 和搜索参数按正式分片记录，进程数已经按种子数截断。仅实际限时调度有 `duel_turn_ms`。缓存、牌表预处理和录图开关记录启动请求。
- `candidate_preparation` 和 `baseline_preparation` 分别取服务启动时确认的模式，如 `flat_v1 recent`。`off` 表示未请求，`unsupported` 表示服务明确回退普通方法，`unconfirmed` 表示已请求但未见服务确认。基础模型 `none_v2` 不使用牌表预处理。`deck_v2` 即使启用预处理也可能按批回退，实际行数需另查服务统计。

`exp/duel_report.py` 校验启动表的双向角色与排表范围。配对时还要求两端的基线、引擎、服务路径、预算、并发和预处理请求相同，允许切换候选包、候选实际预处理模式和启动端口。只有一边提供启动表时拒绝比较。两边都没有表的旧实验仍能比较，需另查运行记录确认条件。

双模型 Gumbel 对战在每局的 `GumbelFallbacks` 中记录搜索没有返回动作、最终由根策略选择的决策。数组元素是 `DecisionTimes` 从零开始的下标，编号包含换牌，换牌本身不会回退。空数组表示零次，旧版缺字段表示未知。`duel_pass.py --flips` 在逆转局的两侧分别保留这些下标，可与首个分歧的 `step` 直接比较。

`duel_report.py` 在 `timing.candidate` 和 `timing.baseline` 分别汇总 `gumbel_fallbacks`，其中同时提前停搜的次数为 `gumbel_fallbacks_with_stop`。停搜时若已有搜索结果，则只算停搜。拒绝日志中的回退已包含在总数内，不能另行相加。

记录逻辑不读取权重内容，路径相同不能证明文件未被替换，也无法区分同名的旧 `none` 和 `none_v2`。应保留冻结导出包及其导出记录。启动表含本机路径，仅留在实验目录。完成情况仍看退出码与 `duel.json`。

`--duel` 需要 Bash 4.4 以上和 GNU realpath。在 Linux 上可用 `python3 native/test_sample.py -v` 核对启动记录与两轮实参。测试使用替身，无需模型或 GPU。

`duel.json` 的 `primary`、`opponent` 和 `combined` 分别是候选持第一副、第二副和两轮合并的结果。三个结果都按候选视角统计。和局进入总局数，不计胜。合并区间以每个种子的四局胜率为一个独立样本，用样本均值加减 1.96 倍标准误计算。只有一个种子时不报告区间。`seed_win_histogram[i]` 表示候选赢了 i 局的种子数。

可直接用 C++ 重新核对同一排表的两组分片。检查器会拒绝缺局、重复局、错误的种子、座次或牌组、对战报错和错误的摘要格式。原始日志的 `Seat` 始终指排表第一副牌，手动检查时也要按轮次换算。

完成采样或对战后，用 `python3 exp/audit_search_logs.py "$run"` 另查搜索过程。工具按分片核对完成局数、错误数、手牌年龄屏蔽及指定公开池的安装数量。它按轮次、种子、第一副牌座号汇总 `GUMBEL_REJECT`，保留首个失败位置。模拟世界和动作分支失败后整局仍可能成功，不能把这些计数当作对局错误或全部归给首位行动者。仅从引擎 `8ac4908` 起才有此诊断。旧版缺报时不能把空列表解释为零拒绝。

双模型对战同时记录第一副牌的 `Steps` 和第二副牌的 `OpponentSteps`，均由对应策略独立计数，不含换牌。`exp/duel_report.py` 在两轮中按实际持牌者汇总 `DecisionTimes`，即使没有设置回合时限也会核对步数及双方各一次换牌。每次决策均值不含换牌，回合时限计入换牌并分开计时。旧日志缺少 `OpponentSteps` 时只能独立核对第一副牌的步数，缺少整份 `DecisionTimes` 时只支持旧单侧成本。不同计时格式不能混入同一批。

```sh
run=data/compare-8740000
native/build/check_matchups "$run/plan.json" --duel "$run"/primary-*.jsonl --swap "$run"/opponent-*.jsonl
```

### 从原对战复盘败局

新版双模型日志在每条 `DecisionTimes` 中追加选择前的合法动作数 `LegalCount` 和所选动作在原始合法列表中的零起始下标 `LegalIndex`，包括换牌。记录写在决策计时之后，仅供离线分析。第十三批等旧日志仍可统计胜率和延迟，缺少动作下标时不能复盘原局。

保留原引擎版本、排表、轮次和第一副牌的座位。从同一轮分片中提取目标局，每行一局。下面以首轮分片中的第一局为例。

```sh
head -n 1 "$run/primary-0.jsonl" > "$run/case-primary.jsonl"
native/build/cpp/Experiment autostone-replay-verify "matchups=$run/plan.json" \
  "in=$run/case-primary.jsonl" "turn_log=$run/case-primary-turns.jsonl"
```

无需加载策略。逐步核对座位、回合、合法数与下标，再核对胜负、总回合、双方步数和回合结束统计。输出文件必须是新路径，整份输入通过后才写入最终路径。合法数相同不能保证跨版本动作顺序相同。按 `ActorSeat` 判断当前观察方，`primary` 轮的候选座位为 `Seat`，`opponent` 轮为 `3 - Seat`。旧字段 `Side` 只反映相对第一副牌的座位关系。回合记录含各自可见手牌，不能把对方视角送入决策。回合外选择只显示答复座位和动作类型。`MissedFreeDamageAction` 记录结束回合时首个满足原追加伤害判定的候选动作，便于核实 `MissedFreeDamageSeat1`、`MissedFreeDamageSeat2` 的来源。标记来自复盘，包含对局结算后的信息，不能当作在线动作建议。回放没有原策略搜索树，`V7LethalHitThisTurn` 和 `LethalBoostThisTurn` 未知。斩杀和资源分析用于定位复核案例，不能单凭这些标记归因网络或搜索。

### 单独评测换牌

用同一排表跑两次，第一次让基线做双方换牌，第二次只替换候选所在一方的换牌。换牌后双方均由基线控制，沿用四局配对与固定搜索预算。

```sh
bash native/sample.sh --mulligan-only --duel r12a.pt r12a.pt data/keep-ref 100 8762000 512 12 4
bash native/sample.sh --mulligan-only --duel candidate.pt r12a.pt data/keep-test 100 8762000 512 12 4
uv run --active python exp/duel_report.py data/keep-test/plan.json --training "$batch1/plan.json" "$batch2/plan.json" \
  --primary data/keep-test/primary-*.jsonl --opponent data/keep-test/opponent-*.jsonl --compare-run data/keep-ref
```

`MulliganTrial` 按候选实际座次记录起手卡及各槽保留与否，排除硬币。报告按种子、首副牌座位和持牌方向核对起手顺序，`paired.changed_hands` 统计至少一个槽选择不同的局数。同名牌保留各自的槽位。原动作下标按实体号集合排序，不能直接当作保留位图。

两批都有原动作下标时，`paired.mulligan_t0` 分别列出候选和固定方的下标相同、改变及上下文变化局数。提交次序或合法项数不同记为 `context`，其余情况要求候选下标与保留槽位同步变化。`outcomes` 按换牌变化分组，记录参照到本批的胜负和转移，双方都变时按谁先提交区分。两批均无下标时仅核对起手与保留槽，拒绝单边缺下标的比较。

`paired.total` 始终保留全部四局配对。固定方也变了、或双方换牌相同仍翻转的局，不能直接归因为候选换牌。换牌耗时取 `DecisionTimes` 中各座的第 0 回合，`timing` 只统计换牌后由基线控制的决策。专项不能与全程对战或限时搜索混用。

### 相同回合时限

在同一批种子上另开目录，使用 `--turn-budget-ms` 让双方按剩余时间调度，确认每片日志都有相同的时限。保留 Gumbel K16 / K64 作为上限，计时覆盖两方各自的推理、等待与搜索。同座位同回合共享时限，换牌单列为回合 0。根策略得到分数后若已没时间就直接选择，后续每轮用上一阶段耗时预估下一阶段，时间不足时仅用已完成的阶段。已发出的推理和已经开始的阶段不会被中止，仍可能超时。限时模式只用于双模型对战。

```sh
run=data/timed-8740000
bash native/sample.sh --turn-budget-ms 500 --duel candidate.pt r12a.pt "$run" 100 8740000 512 12 4
uv run --active python exp/duel_report.py "$run/plan.json" --training "$batch1/plan.json" "$batch2/plan.json" \
    --primary "$run"/primary-*.jsonl --opponent "$run"/opponent-*.jsonl --turn-budget-ms 500 > "$run/report.json"
```

`batch1`、`batch2` 指生成训练数据的两个目录，按实际训练范围给全排表。报告 `total` 是打完整局的结果，`turn_budget.total` 以先超时者判负。后者用 `mode=scheduled` 标记对战时已启用时限的结果，`mode=posthoc` 代表固定搜索完成后再套用时限。职业与流派矩阵按这两种胜负口径分别列出。每方的 `search_stops` 记录提前停止搜索的决策数，`first_timeouts` 统计先超时的局数。不同并发度会改变排队时间，保持进程数和并发数相同。

只有 `scheduled` 在 `turn_budget.candidate` 和 `turn_budget.baseline` 下增报 `search_stop_timing`。`by_seat` 的 `"1"`、`"2"` 用实际行动座位，交换持牌方后仍按模型归属汇总。以下两种分类各自合计为 `search_stops`。

- **本座本回合的累计用时**按带 `StoppedForTime` 的整次决策划分。返回时仍在时限内或恰好用完记 `ended_within_budget`，开始时未超、返回时已超记 `crossed_budget`，开始前已超记 `started_over_budget`。
- **相对整局首次超时的行动顺序**分为整局未超时 `no_timeout`、首次超时前 `before_first_timeout`、首次超时的那次决策 `at_first_timeout`、本方或对方先超时之后 `after_own_first_timeout`、`after_opponent_first_timeout`。换牌也可先超时。后续停搜仍计数，无法再影响该局的限时判定。

`first_timeouts_with_prior_stop` 按局计，表示本方 `first_timeouts` 中同座同回合已有更早停搜决策的局数。报告按 `Choose` 外层耗时累计，引擎在内部用单独的计时器调度。日志没有内部检查时间戳，无法定位跨线决策内部的停搜时刻，也不能据此推断停搜挽回或造成了多少超时。原有胜负、停搜总数与 CSV 口径不变。

### 手动评测一轮

保留 R12a 服务。在采样终端导出候选权重，并在独立端口启动候选服务。使用未参与训练的种子。核对 `paired_seeds` 等于排表种子数、`games` 和 `valid` 均为两倍种子数。看 `seed_wr_ci95` 时每对先后手只算一个独立样本。

```sh
uv run --active python exp/export_native_policy.py "$run/train/final.pt" "$run/rollout-0.jsonl" "$run/candidate"
OMP_NUM_THREADS=1 native/build/policy_server "$run/candidate/policy.pt" &
candidate_pid=$!
printf '候选端口号 '
read -r candidate_port
native/build/matchups native/hsguru-37.2.2-20261214.tsv 100 7200000 512 > "$run/duel.json"
"$engine" autostone-duel model="gpu:127.0.0.1:$candidate_port/0" opp_model="$model" \
    matchups="$run/duel.json" workers=24 search_mode=gumbel rollout_k=16 lethal_ms=0 mull_draws=4 out="$run/games.jsonl"
uv run exp/eval_autostone.py --analyze-only "$run/games.jsonl"
kill "$candidate_pid"
```
