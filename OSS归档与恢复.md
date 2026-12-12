# 可选的阿里云 OSS 归档

`oss_archive.py` 与现有 `dbtools.py` 并行使用。默认不会上传任何数据。只有显式调用 upload 或指定 OSS 恢复来源时才会运行官方 `aliyun oss cp`。本地 prepare 和 restore 只依赖 Python 标准库，可脱离云端使用。

## 生成本地归档

在受限、容量足够的本地目录运行。每次使用全新路径。归档包含敏感数据库与报表，请勿放在公开仓库或静态资源目录。先保留原有独立备份。

```sh
umask 077
ARCHIVE="/data/backups/erp-$(date +%Y%m%d-%H%M%S)"
RECEIPT=$(python3 oss_archive.py prepare /data/erp.sqlite3 "$ARCHIVE") || exit 1
printf '%s\n' "$RECEIPT"
```

请独立保存命令输出的 64 位清单 SHA-256 和对应路径，用于在新主机上校验恢复来源。仅凭同一存储桶中未经独立验证的清单不能证明来源可信。

工具使用 dbtools 在线快照，保留完整的 erp.sqlite3。另从同一个快照导出 job_reports.payload 和 product_sources.blob，每种内容按 SHA-256 保留一份，manifest.json 中的 report、product 字段将记录 ID 映射到文件哈希。这样可以按 ID 单独恢复文件，但整库快照仍含原附件，需额外预留相应存储空间。工具不会删除主库中的 BLOB，也不会改变在线下载路径。

## 可选上传

在可信主机配置官方阿里云 CLI，确认 `aliyun oss cp --help` 可用，并为专用私有存储桶配置读写权限。请按公司要求设置访问控制、加密、版本和保留策略。凭据留在本机 CLI 配置中。示例中的桶名须替换为本企业已授权的目标。

```sh
OSS_PREFIX=oss://example-private-bucket/erp
python3 oss_archive.py upload "$ARCHIVE" "$OSS_PREFIX" "$RECEIPT"
```

工具验证本地文件后，逐个上传到前缀下以清单 SHA-256 命名的目录。每次上传后回读核验，最后发布清单。回读产生下载流量。重试会覆盖同一清单目录的同名对象，不会删除其他目录或本地备份。失败时不要依赖不完整的云端归档。

## 恢复演练

恢复只允许新目标，父目录必须已存在。下面的命令可分别执行。将来源替换为本地归档目录或已配置的 OSS 前缀。整库恢复通过 dbtools 复查完整性、清除旧会话、启用 WAL。单文件恢复不修改任何业务记录。

```sh
SOURCE="$ARCHIVE"
# 如需从已核验的云端归档恢复，使用 SOURCE="$OSS_PREFIX"
python3 oss_archive.py restore "$SOURCE" "$RECEIPT" /data/recovered.sqlite3
python3 oss_archive.py restore "$SOURCE" "$RECEIPT" /data/recovered.xlsx --kind report --id 21
python3 oss_archive.py restore "$SOURCE" "$RECEIPT" /data/recovered.png --kind product --id 36
```

文件 ID 和扩展名请按实际记录选择。恢复后在隔离环境初始化并核对数据，再决定是否切换。测试命令 `python3 -m unittest test_oss_archive` 用内存对象替代云端调用，覆盖哈希冲突、传输失败、本地备份保留、单文件提取、整库恢复和禁止覆盖。真实桶授权、传输与异机恢复仍需另行验收。
