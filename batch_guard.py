"""Compare the business keys read by the operator, not the wall clock or filename."""
import hashlib
import hmac
import json

class Conflict(ValueError):
    pass

def signature(db,kind,rows,digest,actor,revision,reason):
    import ads
    stamp=hashlib.sha256(json.dumps([kind,digest,actor,revision,reason]).encode())
    seen={}
    examples=[]
    count=0
    for line,row in rows:
        if kind in ('spend','wallets'):
            spend=kind=='spend'
            key=(row['account_id' if spend else 'wallet_id'],row['date'])
            if spend and row.get('eligible') is None:
                raise ValueError(f'第 {line} 行缺少合格消耗，确认没有合格消耗请填 0')
            values=(row['spend'],row['eligible']) if spend else (row['balance'],row.get('observed_at'))
            if key in seen:
                if seen[key]!=values:
                    raise Conflict(f'第 {line} 行：同一批次同一账户或钱包日期有不同数据，请核对后重新导入')
                continue
            seen[key]=values
            version=ads.record_version(db,kind,*key)
            if not version:
                continue
            stamp.update(json.dumps([key,version]).encode())
            old=db.execute('SELECT spend,eligible FROM ad_spend WHERE account_id=? AND date=?' if spend else
                           'SELECT balance,observed_at FROM ad_wallets WHERE wallet_id=? AND date=?',key).fetchone()
            if old and tuple(old)!=values:
                count+=1
                if len(examples)<5:
                    examples.append(f'{key[0]} {key[1]} 原值 {tuple(old)} → {values}（金额单位分）')
        elif kind in ('orders','retail','refunds','payments'):
            key=row.get('order_source_id') or row['source_id']
            old=db.execute('SELECT id,status,retail_total_cents FROM tr_orders WHERE source_id=?',(key,)).fetchone()
            stamp.update(json.dumps([key,tuple(old) if old else None]).encode())
        elif kind=='stock':
            key=tuple(row[k] for k in ('sku','warehouse','owner'))
            old=db.execute('SELECT * FROM tr_stock WHERE sku=? AND warehouse=? AND owner=?',key).fetchone()
            stamp.update(json.dumps([key,tuple(old) if old else None]).encode())
    return dict(preview_token=stamp.hexdigest(),count=len(rows),conflicts=count,examples=examples)

def verify(view, token, kind):
    if token is not None:
        if not isinstance(token,str) or not hmac.compare_digest(token.encode(),view['preview_token'].encode()):
            raise Conflict('预览后记录或文件发生变化，整批未入账，请重新预览并核对')
    elif view['conflicts'] and kind in ('spend','wallets'):
        raise Conflict('已有记录金额或采集时点不同，请先预览并提交 preview_token')
