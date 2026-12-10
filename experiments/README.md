# experiments

每个实验一个子目录，只放这个实验自己的程序、步骤和记录。

共用部分仍在原来的位置，不复制进实验目录：

- `../qemu/patches/`：QEMU 补丁
- `../guest/`：共用的 export/import 小程序
- `../control-plane/`：最小 UBM 控制面
- `../docs/`：设计和验证记录

## 清单

- [x] 仓库分法：公共部件不动，新实验进 `experiments/`。
- [ ] 1. 映射还在时删 Decoder 再访问。先放下。目录等开始这个实验再建。
- [x] 2. 页映射、页属性，以及 UB 底层发生了什么。当前走 `ALLOW_MMAP`。步骤见 [page-attrs-allow-mmap/README.md](page-attrs-allow-mmap/README.md)，讨论见 [page-attrs-allow-mmap/ub-cache-discussion.md](page-attrs-allow-mmap/ub-cache-discussion.md)。
- [x] 3. 一次写什么时候算写出去。不另建目录。讨论见 [page-attrs-allow-mmap/ub-cache-discussion.md](page-attrs-allow-mmap/ub-cache-discussion.md)，观察步骤见 [page-attrs-allow-mmap/README.md](page-attrs-allow-mmap/README.md)。
- [ ] 4. `remote_numa`。单独实验，放到后面。背景见 [remote-numa/README.md](remote-numa/README.md)。

## 已有子目录

- [loopback-allow-mmap/](loopback-allow-mmap/)：已跑通的单 Guest 环回，作为基线。import 使用 `OBMM_IMPORT_FLAG_ALLOW_MMAP`。这是非正式环回。
- [page-attrs-allow-mmap/](page-attrs-allow-mmap/)：第 2 条和第 3 条。步骤在 `README.md`，讨论在 `ub-cache-discussion.md`。
- [remote-numa/](remote-numa/)：清单第 4 条。记录启动参数加 `numa_remote`、长度改为 128 MiB 的背景。
