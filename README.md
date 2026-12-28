# Xiaomi 12S (`mayfly`) 5.10 GKI 专属内核 CI

> 永久 `$0` 免费 GitHub Actions 流水线 · 严守 385 个 `vendor_dlkm` 模块 KMI 红线 · 本机 2 秒合壳 + 零写入 `fastboot boot` 内存试跑

## 设计原则
1. **源码基底**：`LineageOS/android_kernel_xiaomi_sm8450` (`lineage-24.0`，Linux `5.10.276`) + `clang-r416183b`（官方 `android12-5.10` 同代编译器）。
2. **核心集成**：
   - `pershoot/KernelSU-Next` (`dev-susfs` 分支，对齐 `uapi: 6` 管理器) + `simonpunk/susfs4ksu` (`gki-android12-5.10` + 3 条共存修复)；
   - 编译期固化干净 `LOCALVERSION`（默认 `-gki`，无 `-dirty`，杜绝运行期 `spoof_uname` 漂移）；
   - 默认开启 TCP BBR（KMI 安全）+ 保留高通原生 `WALT` CPU 与干净 `msm-adreno-tz` GPU 调度；
   - **硬性 KMI 校验闸门**（`scripts/abi_gate.py`）：每次编完自动将 `Module.symvers` 与源码树内 `android/abi_gki_aarch64.xml` 做数值 CRC 逐条比对，出现任意漂移即红灯拦截。
3. **三道主力机防砖保险**：
   - **编译期**：KMI ABI Gate 拦截破 ABI 构建；
   - **合壳期**：`tools/repack-and-test.ps1` 二次解包验算 `kernel` 与 `ramdisk.cpio` SHA256；
   - **试跑期**：只走 `fastboot boot` 纯内存引导（**脚本绝不执行 `fastboot flash`**），异常长按电源键重启 3 秒无损回原核。

## 快速上手

### 1. 推送为 GitHub Public 仓库（享 4核16GB 免费无限时长）
```powershell
cd "Z:\C\antigravity workspace\mayfly-kernel-ci"
git init -b main
git add .
git commit -m "init: mayfly 5.10 GKI CI with KSU-Next, SUSFS & KMI gate"
gh repo create mayfly-kernel-ci --public --source=. --remote=origin --push
```

### 2. 触发首次云端构建（约 15–25 分钟）
```powershell
gh workflow run build-kernel.yml
gh run watch
```
或直接在 GitHub 网页 Actions → `Build Xiaomi 12S (mayfly) 5.10 GKI Kernel` → `Run workflow` 勾选参数启动。

### 3. 首次从手机拉取原版 `boot_a` 母板（仅需做一次，手机只读）
```powershell
.\tools\repack-and-test.ps1 -PullStockBoot
```

### 4. 下载 CI 产物 `Image` 并本机 2 秒合壳 + 零写入试跑
```powershell
# 下载最新一次构建产物中的 Image 与 abi-gate.txt
gh run download --dir .\out\ci-latest

# 合壳并做往返 SHA256 校验（默认 DryRun，不刷不启动）
.\tools\repack-and-test.ps1 -ImagePath .\out\ci-latest\*\Image

# 手机进 Fastboot 后，纯内存试跑（不写任何分区！）
.\tools\repack-and-test.ps1 -ImagePath .\out\ci-latest\*\Image -BootNow

# 开机后 30 秒执行只读体检（核验 385 模块、0 KMI 报错、KSU、BBR、GPU、bus_dcvs）
.\tools\verify-boot.ps1
```

### 5. 确认内存试跑 100% 稳定后再固化（可选）
仅在 `verify-boot.ps1` 全部通过且 Wi-Fi / 蓝牙 LHDC 5.0 / 指纹 / 相机 / KSU 管理器均正常后，再手动执行：
```powershell
fastboot flash boot_a "<验证通过的 boot_mayfly_test_*.img>"
```
若日后长测发现任何异常，进 Fastboot 3 秒刷回原版 `local_backups\boot_a_orig.img` 或现有 `AlphaCore v3.1.0` 镜像即可，零清数据风险。

## 二期硬件深水区单变量实验清单（1.0 稳态后再逐项验真）
- `bus_dcvs`（`ddr / llcc / l3` `memlat`）轻载锁高频排查与调优（结合 `verify-boot.ps1` 基线 + `Scene power8` 对照）；
- `pm8350b` / `qcom-battery` 电池真旁路供电与温控阶梯核验；
- UFS 3.1 (`hibern8` / `write_booster`) 与 F2FS GC 调优；
- 未来若切 6.6 体系 ROM，可扩展独立 workflow 对接 `DoraCore Rebase-6.6`。
