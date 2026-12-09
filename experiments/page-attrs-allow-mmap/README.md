# page-attrs-allow-mmap

第 2 条：在 `ALLOW_MMAP` 的 import 路径上，看页映射、页属性，以及 UB 底层发生了什么。

这个目录目前只有观察步骤。还没有这次实验的结果。`remote_numa` 不在这里做，它是清单第 4 条。

基线环回见 [../loopback-allow-mmap/](../loopback-allow-mmap/)。

## 要看的三样

映射还在时看前两样。第三样是关掉映射的时候。

1. `/proc/<pid>/maps` 和 `smaps` 把这段 import 记成什么 VMA。
2. 页表项指向的物理地址，是不是这次 Decoder 用的那个 HPA。
3. 关掉映射时，为什么会走到 MAR 的 drain。源码调用链已经对过。drain 在协议里具体清的是 CPU cache，还是总线上尚未完成的写，文档里还没有对上，不能当成已经确认。

## 第 1 样：映射还在时看 maps 和 smaps

现有 helper 在比对之后马上 `munmap`。`stage3_loopback.py --keep` 只留下 export/import 区域和 Decoder 表，不会留下一个还握着映射的进程。所以要另开一个进程，用 `O_RDWR`、不带 `O_SYNC` 打开 import 的 `/dev/obmm_shmdevN`，mmap 之后停住。

`/dev/obmm_*` 匹配不到控制设备 `/dev/obmm`。`/dev/obmm` 在 obmm 模块加载时出现。`/dev/obmm_shmdevN` 要等一次 export 或 import 建出 region 之后才出现。环回脚本默认结束时会清理区域。Guest 上如果只看到 `/dev/obmm_*` 不存在，还要再看 `/dev/obmm` 在不在。

在环回已经成功、import 的 shmdev 还在时：

```bash
python3 - <<'PY'
import mmap, os, time
path = "/dev/obmm_shmdev2"   # 换成这次 import 打出的 shmdev
size = 0x200000
fd = os.open(path, os.O_RDWR)  # 不带 O_SYNC，对应 ALLOW_MMAP 下的 NORMAL
m = mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
print("pid=%d path=%s" % (os.getpid(), path), flush=True)
time.sleep(3600)
PY
```

另开一个终端：

```bash
grep obmm_shmdev /proc/<pid>/maps
grep -A 20 obmm_shmdev /proc/<pid>/smaps
```

`maps` 和 `smaps` 的 `VmFlags` 不记录页表里的缓存属性位。这一步只回答 VMA 是什么映射，不回答这一页能不能进 CPU cache。
