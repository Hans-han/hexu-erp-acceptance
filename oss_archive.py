"""Local verified ERP snapshots, optional Aliyun OSS copies and selective recovery."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile

import dbtools

BLOBS = {'report': ('job_reports', 'payload'), 'product': ('product_sources', 'blob')}


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def checked(path, expected):
    if path.is_symlink() or not path.is_file() or digest(path) != expected:
        raise ValueError('文件缺失或 SHA-256 不符：' + path.name)
    return path


def prepare(db_path, folder):
    # Require a fresh private folder. Never touch previous backups, even on failure.
    folder.mkdir(mode=0o700)
    snapshot = folder / 'erp.sqlite3'
    with snapshot.open('xb') as stream:
        dbtools.backup(db_path, stream)
        stream.flush()
        os.fsync(stream.fileno())
    index = {'version': 1, 'database': digest(snapshot)}
    with closing(dbtools.readonly(snapshot)) as db:
        for kind, (table, column) in BLOBS.items():
            index[kind] = {}
            for key, blob in db.execute(f'SELECT id,{column} FROM {table} WHERE {column} IS NOT NULL'):
                sha = hashlib.sha256(blob).hexdigest()
                target = folder / sha
                if not target.exists():
                    with target.open('xb') as stream:
                        stream.write(blob)
                checked(target, sha)
                index[kind][str(key)] = sha
    # Publish the manifest last. Incomplete archives have no usable receipt.
    path = folder / 'manifest.json'
    with path.open('x', encoding='utf8') as out:
        json.dump(index, out, sort_keys=True, separators=(',', ':'))
        out.flush()
        os.fsync(out.fileno())
    return digest(path)


def validate_sha(value):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{64}',value):
        raise ValueError('需要完整的 SHA-256 摘要')
    return value


def manifest(folder, receipt):
    path = checked(folder / 'manifest.json', validate_sha(receipt))
    data = json.loads(path.read_text(encoding='utf8'))
    if not isinstance(data,dict) or data.get('version') != 1:
        raise ValueError('不支持的归档版本')
    validate_sha(data.get('database'))
    for kind in BLOBS:
        if not isinstance(data.get(kind), dict):
            raise ValueError('归档缺少文件清单')
        for key, sha in data[kind].items():
            if not key.isdecimal():
                raise ValueError('无效文件编号')
            validate_sha(sha)
    return data


def oss_root(prefix, receipt):
    # No local paths, relative segments, wildcards, or CLI flags in the OSS location.
    if not re.fullmatch(r'oss://[a-z0-9][a-z0-9-]{1,61}[a-z0-9](?:/[A-Za-z0-9_-]+)*', prefix):
        raise ValueError('请使用 oss://bucket/erp 形式的私有归档前缀')
    return prefix + '/' + validate_sha(receipt) + '/'


def copy(src, dest):
    command = ['aliyun', 'oss', 'cp', str(src), str(dest), '-f']
    try:
        subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=3600,
                       env=dict(os.environ, ALIBABA_CLOUD_CLI_TELEMETRY_DISABLE='1'))
    except (OSError, subprocess.SubprocessError) as err:
        raise ValueError('OSS 传输失败，请检查 CLI、凭据、网络与存储桶授权') from err


def upload(folder, prefix, receipt):
    root = oss_root(prefix, receipt)
    folder = folder.resolve(strict=True)
    data = manifest(folder, receipt)
    objects = {sha:sha for kind in BLOBS for sha in data[kind].values()}
    objects['erp.sqlite3'] = data['database']
    objects['manifest.json'] = receipt
    for name, sha in objects.items():
        checked(folder / name, sha)
    with tempfile.TemporaryDirectory() as tmp:
        for name, sha in objects.items():
            copy(folder / name, root + name)
            downloaded = Path(tmp) / name
            copy(root + name, downloaded)
            checked(downloaded, sha).unlink()
    return len(objects)


def restore(source, receipt, target, kind='database', key=None):
    if kind not in ('database', *BLOBS) or (kind=='database') != (key is None):
        raise ValueError('商品或报表恢复必须指定记录编号，整库恢复不能指定编号')
    if os.path.lexists(target):
        raise ValueError('恢复目标已存在，不能覆盖')
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='.oss-restore-') as tmp:
        folder = Path(tmp).resolve()
        remote = source.startswith('oss://')
        root = oss_root(source,receipt) if remote else Path(source).resolve(strict=True)
        def fetch(name):
            if remote:
                copy(root+name, folder / name)
            else:
                src = root / name
                if src.is_symlink() or not src.is_file():
                    raise ValueError('本地归档文件不可用')
                shutil.copyfile(src, folder / name)
        fetch('manifest.json')
        data = manifest(folder, receipt)
        if kind == 'database':
            fetch('erp.sqlite3')
            with checked(folder / 'erp.sqlite3', data['database']).open('rb') as stream:
                dbtools.restore(stream, target)
        else:
            sha = data[kind].get(str(key))
            if not sha:
                raise ValueError('归档中未找到该记录的文件')
            fetch(sha)
            staged = checked(folder / sha, sha)
            staged.chmod(0o600)
            os.link(staged, target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest='action', required=True)
    local = subs.add_parser('prepare')
    local.add_argument('db', type=Path)
    local.add_argument('folder', type=Path)
    send = subs.add_parser('upload')
    send.add_argument('folder', type=Path)
    send.add_argument('prefix')
    send.add_argument('receipt')
    get = subs.add_parser('restore')
    get.add_argument('source')
    get.add_argument('receipt')
    get.add_argument('target', type=Path)
    get.add_argument('--kind', choices=['database', *BLOBS], default='database')
    get.add_argument('--id', type=int)
    args = parser.parse_args()
    try:
        if args.action == 'prepare':
            print(prepare(args.db,args.folder))
        elif args.action == 'upload':
            print(json.dumps({'verified_objects':upload(args.folder,args.prefix,args.receipt)}))
        else:
            restore(args.source,args.receipt,args.target,args.kind,args.id)
            print(json.dumps({'restored':args.kind}))
    except (ValueError, OSError, sqlite3.Error) as err:
        parser.exit(1, str(err)+'\n')


if __name__ == '__main__':
    main()
