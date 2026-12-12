"""Generate and verify independent Compose projects. Never launches Docker."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import stat

SOURCE = Path(__file__).resolve().parent
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
DOMAIN = re.compile(rf"(?:{LABEL}\.)+[a-z]{{2,63}}")
ADMIN = re.compile(r"ERP_ADMIN_PASSWORD=([a-zA-Z0-9_-]{32,128})\n")


def validate(companies):
    if not isinstance(companies, list) or not companies:
        raise ValueError("请指定公司")
    used = set()
    for item in companies:
        if not isinstance(item, dict) or set(item) != {"code", "domain", "id"}:
            raise ValueError("公司资料不完整")
        code, domain, uid = (item[k] for k in ("code", "domain", "id"))
        if not all(isinstance(x, str) for x in (code, domain, uid)):
            raise ValueError("公司资料格式不正确")
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,29}", code) or code == "gateway":
            raise ValueError("公司代码应为小写字母开头的 1–30 位小写字母、数字或连字符，保留 gateway")
        if len(domain) > 253 or not DOMAIN.fullmatch(domain) or not re.fullmatch("[0-9a-f]{32}", uid):
            raise ValueError("请使用完整小写域名及有效公司身份")
        if used.intersection((code, domain, uid)):
            raise ValueError("公司代码、域名、卷身份均不可重复")
        used.update((code, domain, uid))


def project(company):
    code, uid = company["code"], company["id"]
    name = "hexu-" + code
    scope = name + "-" + uid
    env = {"ERP_DB": "/data/erp.sqlite3", "ERP_DEMO": "0", "ERP_SECURE_COOKIE": "1"}
    app = {
        "image": scope + ":local", "entrypoint": ["python", "company_guard.py", code+":"+uid],
        "environment": env, "volumes": ["data:/data"], "read_only": True,
        "cap_drop": ["ALL"], "security_opt": ["no-new-privileges:true"],
        "tmpfs": ["/tmp:rw,noexec,nosuid,size=128m"],
        "logging": {"driver":"json-file", "options":{"max-size":"10m", "max-file":"3"}},
    }
    services = {
        "init": {**app, "environment": {**env, "ERP_ADMIN_USER": "admin-"+code},
                 "env_file": ["./admin.env"], "command":["python","server.py","--init"], "restart":"no"},
        "web": {**app, "build":{"context":str(SOURCE)}, "restart":"unless-stopped",
                "environment": {**env, "ERP_TRUSTED_PROXY":"proxy-"+code},
                "networks":{"default":{}, "edge":{"aliases":["web-"+code]}},
                "command":["gunicorn","--bind","0.0.0.0:8000","--workers","2","--threads","3",
                           "--timeout","90","--access-logfile","-","--error-logfile","-","server:application"],
                "depends_on":{"init":{"condition":"service_completed_successfully"}},
                "healthcheck":{"test":["CMD","python","-c",
                     "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=3).read()"],
                     "interval":"15s", "timeout":"5s", "retries":5, "start_period":"15s"}},
        "worker": {**app, "command":["python","worker.py"], "restart":"unless-stopped",
                   "depends_on":{"web":{"condition":"service_healthy"}}},
    }
    return {"name":name, "services":services, "volumes":{"data":{"name":scope+"-data"}},
            "networks":{"default":{"name":scope+"-internal"}, "edge":{"name":scope+"-edge"}}}


def gateway(companies):
    networks, attached, sites = {}, {}, []
    for c in companies:
        code = c["code"]
        networks[code] = {"name":project(c)["networks"]["edge"]["name"], "external":True}
        attached[code] = {"aliases":["proxy-"+code]}
        sites.append(c["domain"]+" {\n    encode zstd gzip\n    header Strict-Transport-Security "
                     '"max-age=31536000"\n    reverse_proxy web-'+code+":8000\n}\n")
    proxy = {"image":"caddy:2-alpine", "restart":"unless-stopped","ports":["80:80","443:443"],
             "volumes":["./Caddyfile:/etc/caddy/Caddyfile:ro","certs:/data","config:/config"],
             "networks":attached}
    return ({"name":"hexu-gateway","services":{"proxy":proxy},"networks":networks,
             "volumes":{"certs":{},"config":{}}}, "\n".join(sites))


def safe_root(root):
    if root.resolve().is_relative_to(SOURCE) or root.is_symlink():
        raise ValueError("部署目录必须在源码树之外，不能是符号链接")
    if "$" in str(SOURCE):
        raise ValueError("构建路径不可包含 Compose 插值符号")


def private(path):
    info = path.lstat()
    if (info.st_uid != os.geteuid() or info.st_mode & 0o077 or
            not (stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1))):
        raise ValueError(f"权限、属主或链接不安全：{path.name}")


def files(companies):
    def encode(value):
        return json.dumps(value, indent=2, ensure_ascii=False)+"\n"
    proxy, sites = gateway(companies)
    yield "companies.json", encode(companies)
    yield "gateway/compose.json", encode(proxy)
    yield "gateway/Caddyfile", sites
    for c in companies:
        yield c["code"]+"/compose.json", encode(project(c))


def check(root):
    safe_root(root)
    private(root)
    private(root / "companies.json")
    companies = json.loads((root/"companies.json").read_text())
    validate(companies)
    passwords = set()
    for subdir in ["gateway"]+[c["code"] for c in companies]:
        folder = root/subdir
        private(folder)
        if (folder/".env").exists():
            raise ValueError("禁止部署目录内隐式加载 .env")
        if subdir == "gateway":
            continue
        secret = folder/"admin.env"
        private(secret)
        match = ADMIN.fullmatch(secret.read_text())
        if not match or match[1] in passwords:
            raise ValueError("初始密码格式无效或多家公司共用密码")
        passwords.add(match[1])
    for name, contents in files(companies):
        path = root/name
        private(path)
        if path.read_text() != contents:
            raise ValueError(f"部署配置偏离预期：{name}")
    return len(companies)


def create(root, specs):
    safe_root(root)
    companies = []
    for spec in specs:
        code, _, domain = spec.partition("=")
        companies.append({"code":code, "domain":domain.lower(), "id":secrets.token_hex(16)})
    validate(companies)
    root.mkdir(mode=0o700)
    for name, contents in files(companies):
        path = root/name
        path.parent.mkdir(mode=0o700, exist_ok=True)
        with open(path, "x", opener=lambda path,flags: os.open(path,flags,0o600)) as out:
            out.write(contents)
    for c in companies:
        secret = root/c["code"]/"admin.env"
        with open(secret, "x", opener=lambda path,flags: os.open(path,flags,0o600)) as out:
            out.write("ERP_ADMIN_PASSWORD="+secrets.token_urlsafe(36)+"\n")
    return check(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action",required=True)
    new = commands.add_parser("create")
    new.add_argument("root", type=Path)
    new.add_argument("companies",nargs="+",metavar="code=domain")
    commands.add_parser("check").add_argument("root", type=Path)
    args = parser.parse_args()
    try:
        count = create(args.root,args.companies) if args.action=="create" else check(args.root)
    except (ValueError,OSError) as exc:
        parser.error(str(exc))
    print(f"已校验 {count} 个公司项目及独立网关，未执行部署。")
