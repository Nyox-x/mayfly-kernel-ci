# Xiaomi 12S (`mayfly`) 5.10 GKI 专属内核 CI

> 永久 `$0` 免费 GitHub Actions 流水线 · 2725 条实机真 KMI 闸门（0 漂移 / 0 缺失 / 0 提供者迁移）· PC 端安全合壳 + `AVB0` 摘要校验 + `boot_b` 5 秒一键回滚

## 设计原则
1. **源码与工具链基底**：
   - `LineageOS/android_kernel_xiaomi_sm8450` (`lineage-24.0`，Linux `5.10.276`) + AOSP `clang-r596125`（`android-17.0.0_r1` / Clang 22.0.2 build `15071444`，Full LTO + CFI + BTI），精准对齐实机 DerpFest 17 `/vendor_dlkm` 的 390 个官方模块；
   - 配置片段完整包含 `gki_defconfig` + `vendor/waipio_GKI.config` + `vendor/xiaomi_GKI.config` + `vendor/mayfly_GKI.config` + **`vendor/debugfs.config`**，并硬断言 `CONFIG_STACKPROTECTOR_PER_TASK=y` 与 `CONFIG_DEBUG_FS=n`。
2. **核心集成（1.0 纯净基线）**：
   - `pershoot/KernelSU-Next` (`dev-susfs`) + `simonpunk/susfs4ksu` (`gki-android12-5.10` + 3 条共存提交)；
   - 编译期固化干净 `LOCALVERSION`（默认 `-gki`，无 `-dirty`）；
   - 开启 TCP BBR，保留原厂 `vendor_dlkm` 模块（`WALT` CPU、`msm-adreno-tz` GPU 等，**日用主线零替换原厂 `.ko`**）；
   - **严格部署兼容性闸门（`scripts/abi_gate.py` + `scripts/test_abi_gate.py`）**：基于实机提取的 `configs/mayfly_derpfest17_kmi.symvers`（2725 条 `vmlinux` 必需符号）逐条验证，任意 **CRC 漂移 / 缺失符号 / 提供者从 `vmlinux` 迁移进 `.ko`** 一律阻断构建；
   - **G3 构建期代码归属审计（`module-ownership.txt`）**：每次构建输出关键配置实际归属（`=y` 进 `Image` vs `=m` 进未部署 `.ko`）与可复现输入清单（`build-info.txt` + `Module.symvers`）。
3. **三道主力机防砖保险**：
   - **编译期**：KMI 闸门（CRC / 缺失 / 提供者）+ 负向单测拦截破 ABI 构建；
   - **合壳期**：`tools/repack-and-test.ps1` + `scripts/fix_avb_hash.py` 执行 4 项离线硬断言（Kernel SHA256、Ramdisk_b 逐字节不变、AVB0 `img_sz == orig_sz`、AVB0 SHA256），不触碰 `vbmeta_b`；
   - **回滚期**：仅操作活跃槽位 `boot_b`（绝不动 `boot_a` / `vendor_boot` / `vbmeta` / `/data`）；异常时运行 `tools/rollback-boot-b.ps1` 自动校验备份 SHA256、刷回 `boot_b`、强制 `--set-active=b` 核槽并重启。

> [!NOTE]
> 小米 12S 当前 ABL 对 `boot_v4` 的 `fastboot boot` 返回 `OKAY` 后会直接回落闪存，不能用于零写入内存试跑；也不直接刷 `WildKernels/AnyKernel3.zip`（其会重压 `ramdisk` 且可能触发 `patch_vbmeta_flag=auto`）。标准刷机路线统一走 PC 端合壳 + `fix_avb_hash.py` + `boot_b` 单分区刷写 + `rollback-boot-b.ps1` 兜底。

---

## 日常使用流程

### 1. 触发云端构建（约 15–25 分钟，Clang 缓存命中更快）
```powershell
gh workflow run build-kernel.yml
gh run watch
```
或在 GitHub Actions 页面手动触发 `Build Xiaomi 12S (mayfly) 5.10 GKI Kernel`。

### 2. 下载 CI 产物并本机合壳（默认仅离线合壳与 4 项断言，绝不自动刷机）
```powershell
gh run download <RUN_ID> --dir .\out\ci-<RUN_ID>

# 默认以 local_backups\boot_b_alphacore_v3.1.1.img 为母板合壳（保留原 slot b ramdisk）
.\tools\repack-and-test.ps1 -ImagePath .\out\ci-<RUN_ID>\mayfly-510-kernel-*\Image
```

### 3. 经人工确认后仅刷写活跃槽位 `boot_b`
```powershell
fastboot getvar current-slot
fastboot flash boot_b .\out\boot_mayfly_test_<TIMESTAMP>.img
fastboot --set-active=b
fastboot reboot
```

### 4. 开机后验收与 8 维度只读基线体检
```powershell
# 强断言开机验收（内核/模块数/KMI/KSU/BBR/GPU/bus_dcvs）
.\tools\verify-boot.ps1

# 零写入 8 维度只读基线体检（延迟/待机唤醒/内存与DAMON/总线充电/存储/网络qdisc/pstore）
.\tools\mayfly-baseline.ps1
```

### 5. 异常一键 5 秒回滚（必含 `--set-active=b`）
```powershell
.\tools\rollback-boot-b.ps1
```

---

## 演进路线（Wave 0 → Wave 2）
- **Wave 0（底座与归因，0 刷机）**：严格 KMI 闸门 + G3 代码归属审计 + 可复现构建清单 + 8 维度零写入只读基线体检。
- **Wave 1（1.1 日用精修，0–1 刷机）**：先处理零刷机可落地项（BBR v1/qdisc 核查、挂载兼容性清理、DAMON 状态核验），仅合入低风险可切换实验框架。
- **Wave 2（1.2 实证优化，0–1 刷机）**：只针对体检实锤瓶颈做 `A → B → B → A` 对照调优（如 DAMON 低配额冷页回收、唤醒/suspend 生命周期治理、F2FS/UFSHCD/Binder 尾延迟治理）。
- **长期提醒**：未来大版本更新 ROM 变更 `/vendor_dlkm` 模块时，须重新从真机提取更新 `configs/mayfly_derpfest17_kmi.symvers`。
