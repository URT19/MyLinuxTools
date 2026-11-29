#!/usr/bin/env python3
import os
import sys
import json
import time
import socket
import base64
import shutil
import tarfile
import zipfile
import urllib.request
import urllib.parse
import subprocess
import tempfile
import re

APP_VERSION = "v2.3.0"
TMP_DIR = tempfile.mkdtemp(prefix="iso_ss2022_")
PERSIST_DIR = "/opt/isolated-warp-socks"
CORE_BIN_NAME = "warp-sb-core"
SERVICE_NAME = "isolated-warp-socks.service"
SERVICE_PATH = f"/etc/systemd/system/{SERVICE_NAME}"

SS2022_PERSIST_DIR = "/opt/isolated-ss2022"
SS2022_CORE_BIN_NAME = "ss2022-sb-core"
SS2022_SERVICE_NAME = "isolated-ss2022.service"
SS2022_SERVICE_PATH = f"/etc/systemd/system/{SS2022_SERVICE_NAME}"
SS2022_META_PATH = os.path.join(SS2022_PERSIST_DIR, "ss2022_info.json")

DNS_OPTIONS = {
    "1": ("Cloudflare (1.1.1.1)", "1.1.1.1"),
    "2": ("Google (8.8.8.8)", "8.8.8.8"),
    "3": ("Quad9 (9.9.9.9)", "9.9.9.9"),
    "4": ("AdGuard (94.140.14.14)", "94.140.14.14"),
    "5": ("Custom DNS IP", "CUSTOM")
}

INSTA_DOMAINS = [
    "i.instagram.com",
    "i-fallback.instagram.com",
    "graph.instagram.com",
    "graph.facebook.com",
    "cdninstagram.com",
    "fbcdn.net"
]

def cleanup():
    shutil.rmtree(TMP_DIR, ignore_errors=True)

def is_port_in_use(port, host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0

def get_free_local_port(start=39000, end=45000):
    for p in range(start, end):
        if not is_port_in_use(p, "127.0.0.1"):
            return p
    return 39123

def get_public_ip():
    for url in ("https://api.ipify.org", "https://icanhazip.com", "http://ip-api.com/line/?fields=query"):
        try:
            return urllib.request.urlopen(url, timeout=4).read().decode().strip()
        except Exception:
            continue
    return "127.0.0.1"

def select_dns():
    print("\nSelect DNS Server:")
    for k, (label, _) in DNS_OPTIONS.items():
        print(f"   [{k}] {label}")
    dns_choice = input("   Choose DNS [1-5, default: 1]: ").strip() or "1"
    dns_label, dns_ip = DNS_OPTIONS.get(dns_choice, DNS_OPTIONS["1"])
    if dns_ip == "CUSTOM":
        dns_ip = input("   Enter Custom DNS IP: ").strip()
        dns_label = f"Custom ({dns_ip})"
    return dns_label, dns_ip

def list_network_interfaces():
    ifaces = []
    try:
        out = subprocess.check_output(["ip", "-o", "link", "show"], text=True)
        for line in out.splitlines():
            parts = line.split(":", 2)
            if len(parts) >= 2:
                name = parts[1].strip().split("@")[0]
                if name != "lo":
                    ifaces.append(name)
    except Exception:
        pass
    if not ifaces and os.path.isdir("/sys/class/net"):
        ifaces = [n for n in os.listdir("/sys/class/net") if n != "lo"]
    return ifaces

def parse_vless_link(link):
    parsed = urllib.parse.urlparse(link.strip())
    if parsed.scheme.lower() != "vless":
        raise ValueError("Link must start with vless://")
    uuid = parsed.username
    server = parsed.hostname
    port = parsed.port or 443
    qs = urllib.parse.parse_qs(parsed.query)
    def qget(k, default=""):
        return qs.get(k, [default])[0]

    security = qget("security", "none")
    sni = qget("sni") or qget("peer") or server
    alpn_raw = qget("alpn", "")
    alpn = [x.strip() for x in alpn_raw.split(",") if x.strip()] if alpn_raw else []
    fp = qget("fp", "chrome")
    net_type = qget("type", "tcp")
    pbk = qget("pbk", "")
    sid = qget("sid", "")
    flow = qget("flow", "")

    outbound = {
        "type": "vless",
        "tag": "custom-outbound",
        "server": server,
        "server_port": port,
        "uuid": uuid
    }
    if flow:
        outbound["flow"] = flow

    tls_cfg = {
        "enabled": security in ("tls", "reality"),
        "server_name": sni
    }
    if alpn:
        tls_cfg["alpn"] = alpn
    if fp:
        tls_cfg["utls"] = {"enabled": True, "fingerprint": fp}
    if security == "reality":
        reality_cfg = {"enabled": True, "public_key": pbk}
        if sid:
            reality_cfg["short_id"] = sid
        tls_cfg["reality"] = reality_cfg
    if tls_cfg["enabled"]:
        outbound["tls"] = tls_cfg

    if net_type == "ws":
        outbound["transport"] = {
            "type": "ws",
            "path": qget("path", "/"),
            "headers": {"Host": qget("host") or sni}
        }
    elif net_type == "grpc":
        outbound["transport"] = {
            "type": "grpc",
            "service_name": qget("serviceName", "")
        }

    return outbound, f"VLESS ({server}:{port} / {security})"

def parse_vmess_link(link):
    raw = link.strip()
    if not raw.lower().startswith("vmess://"):
        raise ValueError("Link must start with vmess://")
    b64_part = raw[8:].strip()
    b64_part += "=" * ((4 - len(b64_part) % 4) % 4)
    info = json.loads(base64.b64decode(b64_part).decode("utf-8", errors="replace"))

    server = info.get("add", "")
    port = int(info.get("port", 443))
    uuid = info.get("id", "")
    aid = int(info.get("aid", 0))
    scy = info.get("scy", "auto")
    net_type = info.get("net", "tcp")
    tls_flag = str(info.get("tls", "")).lower() in ("tls", "1", "true")
    sni = info.get("sni") or info.get("host") or server
    host_hdr = info.get("host") or sni
    path = info.get("path") or "/"
    fp = info.get("fp") or "chrome"

    outbound = {
        "type": "vmess",
        "tag": "custom-outbound",
        "server": server,
        "server_port": port,
        "uuid": uuid,
        "alter_id": aid,
        "security": scy
    }

    if tls_flag:
        outbound["tls"] = {
            "enabled": True,
            "server_name": sni,
            "utls": {"enabled": True, "fingerprint": fp}
        }

    if net_type == "ws":
        outbound["transport"] = {
            "type": "ws",
            "path": path,
            "headers": {"Host": host_hdr}
        }
    elif net_type == "grpc":
        outbound["transport"] = {
            "type": "grpc",
            "service_name": info.get("path", "")
        }

    return outbound, f"VMess ({server}:{port} / {net_type})"

def download_isolated_core(target_dir, bin_name=CORE_BIN_NAME):
    dest_bin = os.path.join(target_dir, bin_name)
    if os.path.isfile(dest_bin) and os.access(dest_bin, os.X_OK):
        return dest_bin

    arch = os.uname().machine
    sb_arch = "amd64" if arch in ("x86_64", "amd64") else "arm64"
    version = "1.10.1"
    url = f"https://github.com/SagerNet/sing-box/releases/download/v{version}/sing-box-{version}-linux-{sb_arch}.tar.gz"
    tgz_path = os.path.join(TMP_DIR, f"sb_iso_{bin_name}.tar.gz")

    print(f"⏳ Downloading isolated core binary ({sb_arch})...")
    urllib.request.urlretrieve(url, tgz_path)

    with tarfile.open(tgz_path, "r:gz") as tar:
        for member in tar.getmembers():
            if member.name.endswith("/sing-box"):
                member.name = bin_name
                tar.extract(member, target_dir)
                break

    os.chmod(dest_bin, 0o755)
    return dest_bin

def ensure_tor_binary(target_dir):
    if shutil.which("tor"):
        return shutil.which("tor")

    tor_bin = os.path.join(target_dir, "tor")
    if os.path.isfile(tor_bin) and os.access(tor_bin, os.X_OK):
        return tor_bin

    arch = os.uname().machine
    static_urls = []
    if arch in ("x86_64", "amd64"):
        static_urls = [
            "https://archive.torproject.org/tor-package-archive/torbrowser/14.0.3/tor-expert-bundle-linux-x86_64-14.0.3.tar.gz",
            "https://dist.torproject.org/torbrowser/14.0.4/tor-expert-bundle-linux-x86_64-14.0.4.tar.gz",
            "https://dist.torproject.org/torbrowser/14.5.1/tor-expert-bundle-linux-x86_64-14.5.1.tar.gz",
            "https://dist.torproject.org/torbrowser/15.0/tor-expert-bundle-linux-x86_64-15.0.tar.gz",
        ]
    else:
        static_urls = [
            "https://archive.torproject.org/tor-package-archive/torbrowser/14.0.3/tor-expert-bundle-linux-aarch64-14.0.3.tar.gz",
            "https://dist.torproject.org/torbrowser/14.0.4/tor-expert-bundle-linux-aarch64-14.0.4.tar.gz",
            "https://dist.torproject.org/torbrowser/14.5.1/tor-expert-bundle-linux-aarch64-14.5.1.tar.gz",
        ]

    try:
        html = urllib.request.urlopen("https://dist.torproject.org/torbrowser/", timeout=6).read().decode("utf-8", errors="ignore")
        vers = sorted(set(re.findall(r'href="(\d+\.\d+(?:\.\d+)?)/"', html)), key=lambda s: [int(x) for x in s.split(".")], reverse=True)
        tor_arch = "x86_64" if arch in ("x86_64", "amd64") else "aarch64"
        for v in vers[:4]:
            static_urls.insert(0, f"https://dist.torproject.org/torbrowser/{v}/tor-expert-bundle-linux-{tor_arch}-{v}.tar.gz")
    except Exception:
        pass

    print("⏳ Fetching Tor binary...")
    for u in static_urls:
        try:
            arc_path = os.path.join(TMP_DIR, "tor_bundle.tar.gz")
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp, open(arc_path, "wb") as out_f:
                shutil.copyfileobj(resp, out_f)

            extract_dir = os.path.join(TMP_DIR, "tor_ext")
            os.makedirs(extract_dir, exist_ok=True)
            with tarfile.open(arc_path, "r:gz") as tar:
                tar.extractall(extract_dir)

            tor_sub = os.path.join(extract_dir, "tor")
            if os.path.isdir(tor_sub) and os.path.isfile(os.path.join(tor_sub, "tor")):
                dest_tor_dir = os.path.join(target_dir, "tor_bundle")
                shutil.copytree(tor_sub, dest_tor_dir, dirs_exist_ok=True)
                final_bin = os.path.join(dest_tor_dir, "tor")
                os.chmod(final_bin, 0o755)
                return final_bin
        except Exception:
            continue

    if os.geteuid() == 0:
        print("⏳ Installing Tor via system package manager...")
        if shutil.which("apt-get"):
            subprocess.run(["apt-get", "update", "-qq"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["apt-get", "install", "-y", "-qq", "tor"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif shutil.which("dnf"):
            subprocess.run(["dnf", "install", "-y", "-q", "tor"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif shutil.which("yum"):
            subprocess.run(["yum", "install", "-y", "-q", "tor"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif shutil.which("apk"):
            subprocess.run(["apk", "add", "--no-cache", "tor"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        if shutil.which("tor"):
            subprocess.run(["systemctl", "stop", "tor"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run(["systemctl", "disable", "tor"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return shutil.which("tor")

    raise RuntimeError("Could not download or install Tor binary automatically.")

def ensure_psiphon_binary(target_dir):
    for cand in ("psiphon-tunnel-core", "psiphon"):
        if shutil.which(cand):
            return shutil.which(cand)
    ps_bin = os.path.join(target_dir, "psiphon-tunnel-core")
    if os.path.isfile(ps_bin) and os.access(ps_bin, os.X_OK):
        return ps_bin

    arch = os.uname().machine
    ps_arch = "amd64" if arch in ("x86_64", "amd64") else "arm64"
    urls = [
        f"https://github.com/Psiphon-Labs/psiphon-tunnel-core/releases/latest/download/psiphon-tunnel-core-linux-{ps_arch}",
        f"https://raw.githubusercontent.com/Psiphon-Labs/psiphon-tunnel-core-binaries/master/linux/psiphon-tunnel-core-x86_64" if ps_arch == "amd64" else f"https://raw.githubusercontent.com/Psiphon-Labs/psiphon-tunnel-core-binaries/master/linux/psiphon-tunnel-core-arm64"
    ]
    print(f"⏳ Downloading Psiphon tunnel core ({ps_arch})...")
    for u in urls:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp, open(ps_bin, "wb") as out_f:
                shutil.copyfileobj(resp, out_f)
            if os.path.getsize(ps_bin) > 100000:
                os.chmod(ps_bin, 0o755)
                return ps_bin
        except Exception:
            continue
    raise RuntimeError("Could not download Psiphon binary.")

def start_tor_socks(target_dir):
    tor_bin = ensure_tor_binary(target_dir)
    socks_port = get_free_local_port(39100, 39900)
    data_dir = os.path.join(target_dir, f"tor_data_{socks_port}")
    os.makedirs(data_dir, exist_ok=True)
    torrc_path = os.path.join(target_dir, f"torrc_{socks_port}")
    with open(torrc_path, "w") as f:
        f.write(
            f"SocksPort 127.0.0.1:{socks_port}\n"
            f"DataDirectory {data_dir}\n"
            f"ClientUseIPv6 0\n"
            f"Log notice stdout\n"
        )

    env = os.environ.copy()
    tor_dir = os.path.dirname(tor_bin)
    env["LD_LIBRARY_PATH"] = f"{tor_dir}:{env.get('LD_LIBRARY_PATH', '')}".rstrip(":")

    print(f"⏳ Bootstrapping Tor circuit on 127.0.0.1:{socks_port}...")
    proc = subprocess.Popen([tor_bin, "-f", torrc_path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    for _ in range(60):
        if is_port_in_use(socks_port, "127.0.0.1"):
            break
        if proc.poll() is not None:
            err_out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"Tor exited unexpectedly: {err_out.strip()}")
        time.sleep(0.5)

    print("⏳ Waiting for Tor circuit 100% bootstrap...")
    for _ in range(30):
        try:
            res = subprocess.run(
                ["curl", "-s", "--max-time", "5", "--socks5-hostname", f"127.0.0.1:{socks_port}", "https://check.torproject.org/api/ip"],
                capture_output=True, text=True
            )
            if res.returncode == 0 and '"IsTor":true' in res.stdout:
                break
        except Exception:
            pass
        time.sleep(1)

    return proc, socks_port

def start_psiphon_socks(target_dir, region="AT"):
    ps_bin = ensure_psiphon_binary(target_dir)
    socks_port = get_free_local_port(40100, 40900)
    cfg_path = os.path.join(target_dir, f"psiphon_{socks_port}.json")
    cfg = {
        "LocalSocksProxyPort": socks_port,
        "EgressRegion": region,
        "DataStoreDirectory": os.path.join(target_dir, f"ps_data_{socks_port}")
    }
    os.makedirs(cfg["DataStoreDirectory"], exist_ok=True)
    with open(cfg_path, "w") as f:
        json.dump(cfg, f)
    proc = subprocess.Popen([ps_bin, "-config", cfg_path], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(50):
        if is_port_in_use(socks_port, "127.0.0.1"):
            break
        time.sleep(0.5)
    return proc, socks_port

def generate_wg_keypair():
    pem = subprocess.check_output(["openssl", "genpkey", "-algorithm", "X25519"], stderr=subprocess.DEVNULL)
    raw_priv = subprocess.check_output(["openssl", "pkey", "-outform", "DER"], input=pem, stderr=subprocess.DEVNULL)[-32:]
    raw_pub = subprocess.check_output(["openssl", "pkey", "-pubout", "-outform", "DER"], input=pem, stderr=subprocess.DEVNULL)[-32:]
    return base64.b64encode(raw_priv).decode(), base64.b64encode(raw_pub).decode()

def register_warp():
    print("⏳ Registering fresh Cloudflare WARP WireGuard credentials...")
    priv_key, pub_key = generate_wg_keypair()
    payload = json.dumps({
        "key": pub_key,
        "install_id": "",
        "fcm_token": "",
        "tos": "2026-01-01T00:00:00.000Z",
        "model": "Linux",
        "serial_number": "",
        "locale": "en_US"
    }).encode()

    req = urllib.request.Request(
        "https://api.cloudflareclient.com/v0a2158/reg",
        data=payload,
        headers={
            "Content-Type": "application/json; charset=UTF-8",
            "User-Agent": "okhttp/3.12.1",
            "CF-Client-Version": "a-6.11-2223"
        },
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=10) as res:
        data = json.loads(res.read().decode())

    peer = data["config"]["peers"][0]
    iface = data["config"]["interface"]["addresses"]
    endpoint_host = peer["endpoint"]["host"].split(":")[0]
    if not re.match(r"^\d+\.\d+\.\d+\.\d+$", endpoint_host):
        endpoint_host = "162.159.192.1"

    return {
        "private_key": priv_key,
        "peer_public_key": peer["public_key"],
        "local_v4": f"{iface['v4']}/32",
        "local_v6": f"{iface['v6']}/128",
        "endpoint": endpoint_host,
        "port": 2408
    }

def print_qr_code(text):
    if shutil.which("qrencode"):
        subprocess.run(["qrencode", "-t", "ANSIUTF8", "-m", "2", text])
        return
    try:
        segno_zip = os.path.join(TMP_DIR, "segno.whl")
        urllib.request.urlretrieve(
            "https://files.pythonhosted.org/packages/py3/s/segno/segno-1.6.1-py3-none-any.whl",
            segno_zip
        )
        with zipfile.ZipFile(segno_zip, "r") as zf:
            zf.extractall(TMP_DIR)
        sys.path.insert(0, TMP_DIR)
        import segno
        qr = segno.make(text, error="m")
        qr.terminal(compact=True, border=2)
    except Exception as e:
        print(f"(QR render fallback - copy the link above directly: {e})")

def build_outbound_from_choice(mode, target_dir, extra_procs):
    """ساخت خروجی (outbound) بر اساس انتخاب کاربر: Direct، WARP، Tor، Psiphon، VLESS، VMess یا Interface"""
    if mode == "2":
        warp_cfg = register_warp()
        print(f"✅ WARP Registered! Assigned IPv4: {warp_cfg['local_v4']}")
        return {
            "type": "wireguard",
            "tag": "proxy-out",
            "server": warp_cfg["endpoint"],
            "server_port": warp_cfg["port"],
            "local_address": [warp_cfg["local_v4"], warp_cfg["local_v6"]],
            "private_key": warp_cfg["private_key"],
            "peer_public_key": warp_cfg["peer_public_key"],
            "mtu": 1280
        }, "WARP", False

    elif mode == "3":
        proc, t_port = start_tor_socks(target_dir)
        extra_procs.append(proc)
        print(f"✅ Tor SOCKS5 ready & verified on 127.0.0.1:{t_port}")
        return {
            "type": "socks",
            "tag": "proxy-out",
            "server": "127.0.0.1",
            "server_port": t_port,
            "version": "5",
            "udp_over_tcp": False
        }, "TOR", True

    elif mode == "4":
        reg = input("   Enter Psiphon Region code [default: AT]: ").strip().upper() or "AT"
        proc, p_port = start_psiphon_socks(target_dir, reg)
        extra_procs.append(proc)
        print(f"✅ Psiphon ({reg}) SOCKS5 ready on 127.0.0.1:{p_port}")
        return {
            "type": "socks",
            "tag": "proxy-out",
            "server": "127.0.0.1",
            "server_port": p_port,
            "version": "5",
            "udp_over_tcp": False
        }, "PSIPHON", True

    elif mode == "5":
        link = input("   Paste VLESS or VMess link: ").strip()
        if link.lower().startswith("vless://"):
            ob, desc = parse_vless_link(link)
        elif link.lower().startswith("vmess://"):
            ob, desc = parse_vmess_link(link)
        else:
            raise ValueError("Unsupported link format. Use vless:// or vmess://")
        ob["tag"] = "proxy-out"
        print(f"✅ Parsed {desc}")
        return ob, "XRAY", False

    elif mode == "6":
        ifaces = list_network_interfaces()
        if ifaces:
            print("   Available network interfaces:")
            for idx, iface_name in enumerate(ifaces, 1):
                print(f"      [{idx}] {iface_name}")
            sel = input("   Select interface number or enter interface name (e.g. wg0): ").strip()
            if sel.isdigit() and 1 <= int(sel) <= len(ifaces):
                chosen_iface = ifaces[int(sel) - 1]
            else:
                chosen_iface = sel
        else:
            chosen_iface = input("   Enter existing network interface name (e.g. wg0): ").strip()
        if not chosen_iface:
            raise ValueError("Interface name cannot be empty")
        print(f"✅ Routing traffic via interface: {chosen_iface}")
        return {
            "type": "direct",
            "tag": "proxy-out",
            "bind_interface": chosen_iface
        }, f"IF:{chosen_iface.upper()}", False

    else:
        return {"type": "direct", "tag": "proxy-out"}, "DIRECT", False

def build_ss2022_config(port, dns_ip, out_mode, target_dir, extra_procs):
    outbounds = [
        {"type": "direct", "tag": "direct"},
        {"type": "block", "tag": "block"}
    ]

    if out_mode == "7":
        print("   Select Outbound for Instagram/Music:")
        print("     [2] WARP  [3] Tor  [4] Psiphon  [5] VLESS/VMess  [6] Network Interface")
        sub_mode = input("     Choose [2-6, default: 2]: ").strip() or "2"
        ob, out_label, is_tcp_only = build_outbound_from_choice(sub_mode, target_dir, extra_procs)
        outbounds.append(ob)
        route_rules = [{"protocol": "quic", "outbound": "block"}]
        if is_tcp_only:
            route_rules.append({"network": "udp", "outbound": "block"})
        route_rules.append({"domain_suffix": INSTA_DOMAINS, "outbound": "proxy-out"})
        final_out = "direct"
    else:
        ob, out_label, is_tcp_only = build_outbound_from_choice(out_mode, target_dir, extra_procs)
        if ob["tag"] != "direct":
            outbounds.append(ob)
        route_rules = [{"protocol": "quic", "outbound": "block"}]
        if is_tcp_only:
            route_rules.append({"network": "udp", "outbound": "block"})
        final_out = ob["tag"]

    method = "2022-blake3-aes-128-gcm"
    password = base64.b64encode(os.urandom(16)).decode("ascii")
    server_ip = get_public_ip()

    raw_userinfo = f"{method}:{password}".encode("ascii")
    userinfo_b64 = base64.urlsafe_b64encode(raw_userinfo).decode("ascii").rstrip("=")
    tag_name = urllib.parse.quote(f"SS2022-{out_label}")
    ss_link = f"ss://{userinfo_b64}@{server_ip}:{port}#{tag_name}"

    inbound_cfg = {
        "type": "shadowsocks",
        "tag": "ss-in",
        "listen": "0.0.0.0",
        "listen_port": port,
        "method": method,
        "password": password,
        "sniff": True,
        "sniff_override_destination": not is_tcp_only
    }
    if is_tcp_only:
        inbound_cfg["network"] = "tcp"

    config = {
        "log": {"level": "info", "timestamp": True},
        "dns": {
            "servers": [{"tag": "custom-dns", "address": f"udp://{dns_ip}", "detour": "direct"}],
            "strategy": "ipv4_only"
        },
        "inbounds": [inbound_cfg],
        "outbounds": outbounds,
        "route": {"rules": route_rules, "final": final_out}
    }

    meta = {
        "server_ip": server_ip,
        "port": port,
        "method": method,
        "password": password,
        "out_label": out_label,
        "is_tcp_only": is_tcp_only,
        "ss_link": ss_link
    }
    return config, meta

def monitor_live_traffic(proc, domain_counts):
    seen_clients = set()
    udp_reject_count = 0
    for line in proc.stdout:
        if "socks5: request rejected, code=7" in line:
            udp_reject_count += 1
            if udp_reject_count in (1, 10, 50) or udp_reject_count % 100 == 0:
                print(f"ℹ️  [UDP Blocked for TCP-only SOCKS5] Ignored {udp_reject_count} UDP packet(s)", flush=True)
            continue

        if "FATAL" in line or "ERROR" in line:
            print(f"⚠️ {line.strip()}", flush=True)

        client_match = re.search(r'inbound/shadowsocks\[ss-in\]: inbound connection from ([0-9a-fA-F.:]+):\d+', line)
        if client_match:
            c_ip = client_match.group(1)
            if c_ip not in seen_clients:
                seen_clients.add(c_ip)
                print(f"\n🟢 [NEW CLIENT CONNECTED] IP: {c_ip}\n", flush=True)

        conn_match = re.search(r'outbound/[^\[]+\[(proxy-out|direct|warp)\]: outbound connection to ([^\s]+)', line)
        if conn_match:
            out_tag = conn_match.group(1).upper()
            dest = conn_match.group(2)
            domain_only = dest.rsplit(":", 1)[0] if ":" in dest and not dest.startswith("[") else dest
            domain_counts[domain_only] = domain_counts.get(domain_only, 0) + 1
            rep_count = domain_counts[domain_only]

            is_insta = any(k in dest.lower() for k in ("insta", "fbcdn", "facebook", "cdninstagram", "scontent"))
            icon = "🎵 [INSTA]" if is_insta else "🌐 [WEB]  "
            print(f"{icon} [{out_tag:<10}] -> {dest}  (x{rep_count})", flush=True)

# ==============================================================================
# منوی ۱: اجرای موقت Shadowsocks-2022 + مانیتورینگ زنده با شمارش تکرار دامین‌ها
# ==============================================================================
def run_temp_ss2022_tester():
    print(f"\n--- [1] TEMPORARY SHADOWSOCKS-2022 TESTER & MONITOR ({APP_VERSION}) ---")
    port_in = input("1. Enter Shadowsocks-2022 Port [default: 8448]: ").strip()
    port = int(port_in) if port_in.isdigit() else 8448

    if is_port_in_use(port, "0.0.0.0"):
        print(f"❌ Port {port} is already in use by another service. Choose another port.")
        return

    dns_label, dns_ip = select_dns()

    print("\n3. Select Outbound / Tunnel Mode:")
    print("   [1] Direct Server IP")
    print("   [2] Cloudflare WARP")
    print("   [3] Tor Network")
    print("   [4] Psiphon")
    print("   [5] Xray Link (VLESS / VMess)")
    print("   [6] Existing Network Interface (e.g., WireGuard wg0)")
    print("   [7] Split Routing: Instagram/Music via Outbound, Rest Direct")
    out_mode = input("   Choose Outbound Mode [1-7, default: 1]: ").strip() or "1"

    extra_procs = []
    domain_counts = {}

    try:
        config, meta = build_ss2022_config(port, dns_ip, out_mode, TMP_DIR, extra_procs)
        core_bin = download_isolated_core(TMP_DIR, CORE_BIN_NAME)
        cfg_path = os.path.join(TMP_DIR, "config.json")
        with open(cfg_path, "w") as f:
            json.dump(config, f, indent=2)

        print("\n=================================================================")
        print(f" 🚀 SHADOWSOCKS 2022 SERVER IS LIVE (TEMP)! ({APP_VERSION})")
        print("=================================================================")
        print(f" Server IP : {meta['server_ip']}")
        print(f" Port      : {meta['port']}")
        print(f" Method    : {meta['method']}")
        print(f" Password  : {meta['password']}")
        print(f" DNS       : {dns_label}")
        print(f" Outbound  : {meta['out_label']}{' (TCP-Only Mode)' if meta['is_tcp_only'] else ''}")
        print("-----------------------------------------------------------------")
        print(" 📋 COPY LINK:")
        print(f"\n{meta['ss_link']}\n")
        print("-----------------------------------------------------------------")
        print(" 📱 SCAN QR CODE:")
        print_qr_code(meta['ss_link'])
        print("=================================================================")
        print("📡 LIVE CONNECTION & DOMAIN MONITOR (Press Ctrl+C to stop & clean):")
        print("-----------------------------------------------------------------")

        proc = subprocess.Popen(
            [core_bin, "run", "-c", cfg_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )
        extra_procs.append(proc)
        monitor_live_traffic(proc, domain_counts)

    except KeyboardInterrupt:
        print("\n🛑 Stopping temporary server and cleaning up...")
    except Exception as e:
        print(f"\n❌ Error: {e}")
    finally:
        for p in extra_procs:
            try:
                p.terminate()
                p.wait(timeout=2)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        print("✅ Clean exit. Temporary files removed.")

# ==============================================================================
# منوی ۲: راه‌اندازی دائمی و ایزوله SOCKS5 روی 127.0.0.1 (WARP / Tor / Psiphon / Xray / Interface)
# ==============================================================================
def setup_persistent_warp_socks():
    if os.geteuid() != 0:
        print("\n❌ Error: Root privileges are required. Run as root.")
        return

    if os.path.exists("/etc/systemd/system/warp-socks.service"):
        subprocess.run(["systemctl", "stop", "warp-socks.service"], stderr=subprocess.DEVNULL)
        subprocess.run(["systemctl", "disable", "warp-socks.service"], stderr=subprocess.DEVNULL)
        os.remove("/etc/systemd/system/warp-socks.service")
        shutil.rmtree("/opt/warp-socks", ignore_errors=True)

    print(f"\n--- [2] ISOLATED PERMANENT SOCKS5 SERVICE ({APP_VERSION}) ---")
    if os.path.exists(SERVICE_PATH):
        print(f"⚠️  Existing isolated service ({SERVICE_NAME}) detected.")
        action = input("   [1] Reinstall / Update Port, Outbound & DNS\n   [2] Uninstall & Remove Service\n   [0] Cancel\n   Choose [1/2/0]: ").strip()
        if action == "2":
            subprocess.run(["systemctl", "stop", SERVICE_NAME], stderr=subprocess.DEVNULL)
            subprocess.run(["systemctl", "disable", SERVICE_NAME], stderr=subprocess.DEVNULL)
            if os.path.exists(SERVICE_PATH):
                os.remove(SERVICE_PATH)
            shutil.rmtree(PERSIST_DIR, ignore_errors=True)
            subprocess.run(["systemctl", "daemon-reload"])
            print("✅ Isolated SOCKS5 service completely removed.")
            return
        elif action != "1":
            return
        else:
            subprocess.run(["systemctl", "stop", SERVICE_NAME], stderr=subprocess.DEVNULL)

    port_in = input("1. Enter Local SOCKS5 Port on 127.0.0.1 [default: 33399]: ").strip()
    port = int(port_in) if port_in.isdigit() else 33399

    if is_port_in_use(port, "127.0.0.1"):
        print(f"❌ Port 127.0.0.1:{port} is already occupied! Choose a free port.")
        return

    dns_label, dns_ip = select_dns()

    print("\n3. Select Outbound Engine for Persistent SOCKS5:")
    print("   [2] Cloudflare WARP (Default)")
    print("   [3] Tor")
    print("   [4] Psiphon")
    print("   [5] Xray Link (VLESS / VMess)")
    print("   [6] Existing Network Interface (e.g., WireGuard wg0)")
    ob_mode = input("   Choose Outbound [2-6, default: 2]: ").strip() or "2"

    os.makedirs(PERSIST_DIR, exist_ok=True)
    extra_procs = []
    try:
        ob, out_label, is_tcp_only = build_outbound_from_choice(ob_mode, PERSIST_DIR, extra_procs)
    except Exception as e:
        print(f"❌ Failed to configure outbound: {e}")
        return
    finally:
        for p in extra_procs:
            try:
                p.terminate()
            except Exception:
                pass

    core_bin = download_isolated_core(PERSIST_DIR, CORE_BIN_NAME)
    cfg_path = os.path.join(PERSIST_DIR, "config.json")

    route_rules = []
    if is_tcp_only:
        route_rules.append({"network": "udp", "outbound": "block"})

    config = {
        "log": {"level": "warn", "timestamp": True},
        "dns": {
            "servers": [
                {"tag": "custom-dns", "address": f"udp://{dns_ip}", "detour": ob["tag"]}
            ],
            "strategy": "ipv4_only"
        },
        "inbounds": [{
            "type": "socks",
            "tag": "isolated-socks-in",
            "listen": "127.0.0.1",
            "listen_port": port
        }],
        "outbounds": [
            ob,
            {"type": "block", "tag": "block"}
        ],
        "route": {
            "rules": route_rules,
            "final": ob["tag"]
        }
    }

    with open(cfg_path, "w") as f:
        json.dump(config, f, indent=2)

    check_res = subprocess.run([core_bin, "check", "-c", cfg_path], capture_output=True, text=True)
    if check_res.returncode != 0:
        print(f"❌ Core config validation failed:\n{check_res.stderr}")
        return

    service_unit = f"""[Unit]
Description=Isolated Local SOCKS5 Proxy ({out_label})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={PERSIST_DIR}
ExecStart={core_bin} run -c {cfg_path}
Restart=always
RestartSec=3
LimitNOFILE=65535
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths={PERSIST_DIR}

[Install]
WantedBy=multi-user.target
"""

    with open(SERVICE_PATH, "w") as f:
        f.write(service_unit)

    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", SERVICE_NAME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["systemctl", "restart", SERVICE_NAME], check=True)

    for _ in range(10):
        if is_port_in_use(port, "127.0.0.1"):
            break
        time.sleep(0.3)

    print("\n=================================================================")
    print(f" ✅ ISOLATED PERMANENT SOCKS5 SERVICE IS ACTIVE! ({APP_VERSION})")
    print("=================================================================")
    print(f" Listen Address : 127.0.0.1:{port}")
    print(f" Outbound Mode  : {out_label}")
    print(f" Custom DNS     : {dns_label}")
    print(f" Isolated Dir   : {PERSIST_DIR}")
    print(f" Service Name   : {SERVICE_NAME}")
    print("-----------------------------------------------------------------")
    print(" 🔍 Verifying connection via 127.0.0.1...")
    try:
        out = subprocess.check_output(
            ["curl", "-s", "--max-time", "12", "--socks5-hostname", f"127.0.0.1:{port}", "https://www.cloudflare.com/cdn-cgi/trace"],
            text=True
        )
        for line in out.splitlines():
            if any(line.startswith(k) for k in ("ip=", "loc=", "warp=")):
                print(f"    {line}")
    except Exception as e:
        print(f"    ⚠️ Verification note: {e}")
    print("=================================================================")

# ==============================================================================
# منوی ۳: تست سرعت کامل و حرفه‌ای SOCKS5 (رنگی + رفع خطای 403)
# ==============================================================================
def run_warp_speedtest():
    class C:
        RESET  = "\033[0m"
        BOLD   = "\033[1m"
        CYAN   = "\033[96m"
        GREEN  = "\033[92m"
        YELLOW = "\033[93m"
        RED    = "\033[91m"
        BLUE   = "\033[94m"
        GRAY   = "\033[90m"

    def clear_screen():
        os.system("cls" if os.name == "nt" else "clear")

    clear_screen()
    print(f"{C.CYAN}{C.BOLD}================================================================={C.RESET}")
    print(f"{C.CYAN}{C.BOLD}    COMPREHENSIVE SOCKS5 SPEED & QUALITY TEST ({APP_VERSION}){C.RESET}")
    print(f"{C.CYAN}{C.BOLD}================================================================={C.RESET}")

    default_port = 33399
    cfg_file = os.path.join(PERSIST_DIR, "config.json")
    if os.path.exists(cfg_file):
        try:
            with open(cfg_file) as f:
                c = json.load(f)
                default_port = c["inbounds"][0]["listen_port"]
        except Exception:
            pass

    port_in = input(f"{C.BOLD}1. Enter Local SOCKS5 Port on 127.0.0.1 [default: {default_port}]: {C.RESET}").strip()
    port = int(port_in) if port_in.isdigit() else default_port

    if not is_port_in_use(port, "127.0.0.1"):
        print(f"\n{C.RED}❌ Error: Nothing is listening on 127.0.0.1:{port}!{C.RESET}")
        print("   Please start the SOCKS5 service first using Option [2].")
        return

    print(f"\n{C.BOLD}2. Select Test Payload Size:{C.RESET}")
    print(f"   {C.GREEN}[1]{C.RESET} Quick Test     (Download: 25 MB  | Upload: 10 MB)")
    print(f"   {C.GREEN}[2]{C.RESET} Standard Test  (Download: 100 MB | Upload: 25 MB)")
    print(f"   {C.GREEN}[3]{C.RESET} Heavy Test     (Download: 500 MB | Upload: 100 MB)")
    print(f"   {C.GREEN}[4]{C.RESET} Stress Test    (Download: 1 GB   | Upload: 200 MB)")
    size_choice = input("   Choose Size [1-4, default: 2]: ").strip() or "2"

    size_map = {
        "1": (25, 10),
        "2": (100, 25),
        "3": (500, 100),
        "4": (1024, 200)
    }
    dl_mb, ul_mb = size_map.get(size_choice, (100, 25))
    ul_bytes = ul_mb * 1024 * 1024

    compare_direct = input(f"\n{C.BOLD}3. Compare with Direct Server Speed? [y/N]: {C.RESET}").strip().lower() == "y"

    clear_screen()
    print(f"{C.CYAN}{C.BOLD}⏳ Running speed tests ({dl_mb} MB DL / {ul_mb} MB UL)... Please wait...\n{C.RESET}")

    try:
        trace_out = subprocess.check_output(
            ["curl", "-s", "--max-time", "12", "--socks5-hostname", f"127.0.0.1:{port}", "https://www.cloudflare.com/cdn-cgi/trace"],
            text=True
        )
        trace_dict = dict(line.split("=", 1) for line in trace_out.splitlines() if "=" in line)
        warp_status = trace_dict.get("warp", "unknown").upper()
        warp_ip = trace_dict.get("ip", "unknown")
        warp_loc = trace_dict.get("loc", "unknown")
        warp_colo = trace_dict.get("colo", "unknown")
    except Exception as e:
        print(f"{C.RED}❌ Failed to reach Cloudflare via 127.0.0.1:{port}: {e}{C.RESET}")
        return

    def measure_download(use_proxy=True, label=""):
        print(f"{C.GRAY}   -> Measuring {label} Download ({dl_mb} MB)...{C.RESET}", flush=True)
        chunk_mb = 50
        chunks = max(1, dl_mb // chunk_mb)
        rem_mb = dl_mb % chunk_mb
        plan = [chunk_mb] * chunks + ([rem_mb] if rem_mb > 0 else [])

        total_bytes = 0
        total_time = 0.0
        ttfb_list = []
        last_code = "000"

        for c_mb in plan:
            c_bytes = c_mb * 1024 * 1024
            urls = [
                f"https://speed.cloudflare.com/__down?bytes={c_bytes}",
                "https://ash-speed.hetzner.com/100MB.bin" if c_mb >= 50 else f"https://speed.cloudflare.com/__down?bytes={c_bytes}"
            ]
            success = False
            for u in urls:
                cmd = [
                    "curl", "-s", "-L", "-o", "/dev/null",
                    "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                    "-H", "Referer: https://speed.cloudflare.com/",
                    "-H", "Origin: https://speed.cloudflare.com",
                    "-w", "%{http_code}|%{time_starttransfer}|%{time_total}|%{size_download}",
                    u
                ]
                if "hetzner.com" in u:
                    cmd.extend(["-r", f"0-{c_bytes-1}"])
                if use_proxy:
                    cmd.insert(1, "--socks5-hostname")
                    cmd.insert(2, f"127.0.0.1:{port}")

                res = subprocess.check_output(cmd, text=True).strip().split("|")
                last_code = res[0]
                if last_code in ("200", "206") and float(res[3]) > 100000:
                    ttfb_list.append(float(res[1]) * 1000)
                    total_time += float(res[2])
                    total_bytes += float(res[3])
                    success = True
                    break
            if not success:
                break

        avg_ttfb = sum(ttfb_list) / len(ttfb_list) if ttfb_list else 0.0
        speed_bps = (total_bytes / total_time) if total_time > 0 else 0.0
        return {
            "code": last_code,
            "ttfb_ms": avg_ttfb,
            "total_s": total_time,
            "mbps": (speed_bps * 8) / 1_000_000,
            "mbs": speed_bps / (1024 * 1024),
            "actual_mb": total_bytes / (1024 * 1024)
        }

    def measure_upload(use_proxy=True, label=""):
        print(f"{C.GRAY}   -> Measuring {label} Upload ({ul_mb} MB)...{C.RESET}", flush=True)
        cmd = [
            "curl", "-s", "-X", "POST",
            "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            "-H", "Referer: https://speed.cloudflare.com/",
            "-H", "Origin: https://speed.cloudflare.com",
            "--data-binary", "@-", "-o", "/dev/null",
            "-w", "%{http_code}|%{time_total}|%{speed_upload}|%{size_upload}",
            "https://speed.cloudflare.com/__up"
        ]
        if use_proxy:
            cmd.insert(1, "--socks5-hostname")
            cmd.insert(2, f"127.0.0.1:{port}")
        p1 = subprocess.Popen(["head", "-c", str(ul_bytes), "/dev/zero"], stdout=subprocess.PIPE)
        res = subprocess.check_output(cmd, stdin=p1.stdout, text=True).strip().split("|")
        p1.wait()
        return {
            "code": res[0],
            "total_s": float(res[1]),
            "mbps": (float(res[2]) * 8) / 1_000_000,
            "mbs": float(res[2]) / (1024 * 1024),
            "actual_mb": float(res[3]) / (1024 * 1024)
        }

    w_dl = measure_download(use_proxy=True, label="Proxy")
    w_ul = measure_upload(use_proxy=True, label="Proxy")

    d_dl = d_ul = None
    if compare_direct:
        d_dl = measure_download(use_proxy=False, label="Direct Server")
        d_ul = measure_upload(use_proxy=False, label="Direct Server")

    clear_screen()
    print(f"{C.CYAN}{C.BOLD}╔═══════════════════════════════════════════════════════════════╗{C.RESET}")
    print(f"{C.CYAN}{C.BOLD}║       📊 SOCKS5 SPEED & QUALITY REPORT ({APP_VERSION})             ║{C.RESET}")
    print(f"{C.CYAN}{C.BOLD}╚═══════════════════════════════════════════════════════════════╝{C.RESET}\n")

    status_badge = f"{C.GREEN}{C.BOLD}warp={warp_status}{C.RESET}" if warp_status in ("ON", "PLUS") else f"{C.YELLOW}{C.BOLD}warp={warp_status}{C.RESET}"
    print(f"{C.BLUE}{C.BOLD}▶ [1] TUNNEL & ROUTING IDENTITY{C.RESET}")
    print(f"  ├─ Local Proxy    : {C.BOLD}127.0.0.1:{port}{C.RESET}")
    print(f"  ├─ Tunnel Flag    : {status_badge}")
    print(f"  ├─ Exit Public IP : {C.YELLOW}{C.BOLD}{warp_ip}{C.RESET}")
    print(f"  └─ Edge Location  : {C.BOLD}{warp_loc}{C.RESET} (Cloudflare Colo: {C.CYAN}{warp_colo}{C.RESET})\n")

    dl_color = C.GREEN if w_dl["mbps"] > 50 else (C.YELLOW if w_dl["mbps"] > 10 else C.RED)
    ul_color = C.GREEN if w_ul["mbps"] > 50 else (C.YELLOW if w_ul["mbps"] > 10 else C.RED)

    print(f"{C.BLUE}{C.BOLD}▶ [2] PROXY TUNNEL PERFORMANCE{C.RESET}")
    print(f"  ├─ Ping (TTFB)    : {C.CYAN}{C.BOLD}{w_dl['ttfb_ms']:.0f} ms{C.RESET}")
    print(f"  ├─ Download Speed : {dl_color}{C.BOLD}{w_dl['mbps']:.2f} Mbps{C.RESET} ({w_dl['mbs']:.2f} MB/s)  {C.GRAY}[{w_dl['actual_mb']:.0f} MB in {w_dl['total_s']:.2f}s | HTTP {w_dl['code']}]{C.RESET}")
    print(f"  └─ Upload Speed   : {ul_color}{C.BOLD}{w_ul['mbps']:.2f} Mbps{C.RESET} ({w_ul['mbs']:.2f} MB/s)  {C.GRAY}[{w_ul['actual_mb']:.0f} MB in {w_ul['total_s']:.2f}s | HTTP {w_ul['code']}]{C.RESET}\n")

    if compare_direct and d_dl and d_ul:
        dl_eff = (w_dl["mbps"] / d_dl["mbps"] * 100) if d_dl["mbps"] > 0 else 0
        ul_eff = (w_ul["mbps"] / d_ul["mbps"] * 100) if d_ul["mbps"] > 0 else 0
        ping_diff = w_dl["ttfb_ms"] - d_dl["ttfb_ms"]
        ping_sign = "+" if ping_diff >= 0 else ""

        print(f"{C.BLUE}{C.BOLD}▶ [3] DIRECT SERVER COMPARISON (BASELINE){C.RESET}")
        print(f"  ├─ Direct Ping    : {C.BOLD}{d_dl['ttfb_ms']:.0f} ms{C.RESET}  (Latency Delta: {C.YELLOW}{ping_sign}{ping_diff:.0f} ms{C.RESET})")
        print(f"  ├─ Direct DL      : {C.BOLD}{d_dl['mbps']:.2f} Mbps{C.RESET} ({d_dl['mbs']:.2f} MB/s)  ->  Efficiency: {C.GREEN}{C.BOLD}{dl_eff:.1f}%{C.RESET}")
        print(f"  └─ Direct UL      : {C.BOLD}{d_ul['mbps']:.2f} Mbps{C.RESET} ({d_ul['mbs']:.2f} MB/s)  ->  Efficiency: {C.GREEN}{C.BOLD}{ul_eff:.1f}%{C.RESET}\n")

    print(f"{C.CYAN}{C.BOLD}═════════════════════════════════════════════════════════════════\n{C.RESET}")

# ==============================================================================
# منوی ۴: راه‌اندازی دائمی و ایزوله Shadowsocks-2022 روی systemd
# ==============================================================================
def setup_persistent_ss2022():
    if os.geteuid() != 0:
        print("\n❌ Error: Root privileges are required. Run as root.")
        return

    print(f"\n--- [4] ISOLATED PERMANENT SHADOWSOCKS-2022 SERVICE ({APP_VERSION}) ---")
    if os.path.exists(SS2022_SERVICE_PATH):
        print(f"⚠️  Existing permanent SS2022 service ({SS2022_SERVICE_NAME}) detected.")
        if os.path.exists(SS2022_META_PATH):
            try:
                with open(SS2022_META_PATH) as f:
                    old_meta = json.load(f)
                print(f"   Current Port : {old_meta.get('port')} | Outbound: {old_meta.get('out_label')}")
                print(f"   Current Link : {old_meta.get('ss_link')}")
            except Exception:
                pass

        action = input(
            "   [1] Reinstall / Update Port, Outbound & DNS\n"
            "   [2] Show Saved Link & QR Code\n"
            "   [3] Uninstall & Remove Permanent SS2022 Service\n"
            "   [0] Cancel\n"
            "   Choose [1/2/3/0]: "
        ).strip()

        if action == "2":
            if os.path.exists(SS2022_META_PATH):
                with open(SS2022_META_PATH) as f:
                    m = json.load(f)
                print("\n=================================================================")
                print(f" 📋 SAVED PERMANENT SS2022 LINK ({APP_VERSION})")
                print("=================================================================")
                print(f"\n{m.get('ss_link', '')}\n")
                print_qr_code(m.get("ss_link", ""))
                print("=================================================================")
            else:
                print("❌ Saved link metadata not found.")
            return
        elif action == "3":
            subprocess.run(["systemctl", "stop", SS2022_SERVICE_NAME], stderr=subprocess.DEVNULL)
            subprocess.run(["systemctl", "disable", SS2022_SERVICE_NAME], stderr=subprocess.DEVNULL)
            if os.path.exists(SS2022_SERVICE_PATH):
                os.remove(SS2022_SERVICE_PATH)
            shutil.rmtree(SS2022_PERSIST_DIR, ignore_errors=True)
            subprocess.run(["systemctl", "daemon-reload"])
            print("✅ Permanent Shadowsocks-2022 service completely removed.")
            return
        elif action != "1":
            return
        else:
            subprocess.run(["systemctl", "stop", SS2022_SERVICE_NAME], stderr=subprocess.DEVNULL)

    port_in = input("1. Enter Permanent Shadowsocks-2022 Port [default: 8448]: ").strip()
    port = int(port_in) if port_in.isdigit() else 8448

    if is_port_in_use(port, "0.0.0.0"):
        print(f"❌ Port {port} is already in use by another service! Choose a free port.")
        return

    dns_label, dns_ip = select_dns()

    print("\n3. Select Outbound / Tunnel Mode:")
    print("   [1] Direct Server IP")
    print("   [2] Cloudflare WARP")
    print("   [3] Tor Network")
    print("   [4] Psiphon")
    print("   [5] Xray Link (VLESS / VMess)")
    print("   [6] Existing Network Interface (e.g., WireGuard wg0)")
    print("   [7] Split Routing: Instagram/Music via Outbound, Rest Direct")
    out_mode = input("   Choose Outbound Mode [1-7, default: 1]: ").strip() or "1"

    os.makedirs(SS2022_PERSIST_DIR, exist_ok=True)
    extra_procs = []
    try:
        config, meta = build_ss2022_config(port, dns_ip, out_mode, SS2022_PERSIST_DIR, extra_procs)
    except Exception as e:
        print(f"❌ Failed to configure permanent SS2022: {e}")
        return
    finally:
        for p in extra_procs:
            try:
                p.terminate()
            except Exception:
                pass

    config["log"] = {"level": "warn", "timestamp": True}
    core_bin = download_isolated_core(SS2022_PERSIST_DIR, SS2022_CORE_BIN_NAME)
    cfg_path = os.path.join(SS2022_PERSIST_DIR, "config.json")
    with open(cfg_path, "w") as f:
        json.dump(config, f, indent=2)

    check_res = subprocess.run([core_bin, "check", "-c", cfg_path], capture_output=True, text=True)
    if check_res.returncode != 0:
        print(f"❌ Core config validation failed:\n{check_res.stderr}")
        return

    service_unit = f"""[Unit]
Description=Isolated Permanent Shadowsocks-2022 Server ({meta['out_label']})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={SS2022_PERSIST_DIR}
ExecStart={core_bin} run -c {cfg_path}
Restart=always
RestartSec=3
LimitNOFILE=65535
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths={SS2022_PERSIST_DIR}

[Install]
WantedBy=multi-user.target
"""

    with open(SS2022_SERVICE_PATH, "w") as f:
        f.write(service_unit)

    with open(SS2022_META_PATH, "w") as f:
        json.dump(meta, f, indent=2)

    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", SS2022_SERVICE_NAME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["systemctl", "restart", SS2022_SERVICE_NAME], check=True)

    for _ in range(10):
        if is_port_in_use(port, "0.0.0.0"):
            break
        time.sleep(0.3)

    print("\n=================================================================")
    print(f" ✅ PERMANENT SHADOWSOCKS-2022 SERVICE IS ACTIVE! ({APP_VERSION})")
    print("=================================================================")
    print(f" Server IP    : {meta['server_ip']}")
    print(f" Port         : {meta['port']}")
    print(f" Method       : {meta['method']}")
    print(f" Password     : {meta['password']}")
    print(f" DNS          : {dns_label}")
    print(f" Outbound     : {meta['out_label']}{' (TCP-Only Mode)' if meta['is_tcp_only'] else ''}")
    print(f" Isolated Dir : {SS2022_PERSIST_DIR}")
    print(f" Service Name : {SS2022_SERVICE_NAME}")
    print("-----------------------------------------------------------------")
    print(" 📋 COPY LINK:")
    print(f"\n{meta['ss_link']}\n")
    print("-----------------------------------------------------------------")
    print(" 📱 SCAN QR CODE:")
    print_qr_code(meta['ss_link'])
    print("=================================================================")

def main():
    try:
        print("=================================================================")
        print(f"   ISOLATED WARP & SHADOWSOCKS-2022 TOOLKIT  [{APP_VERSION}]")
        print("=================================================================")
        print("  [1] Temporary Shadowsocks-2022 Tester + Live Traffic Monitor")
        print("  [2] Permanent Isolated SOCKS5 (127.0.0.1:33399 + Custom DNS)")
        print("  [3] Comprehensive SOCKS5 Speed Test (Up to 1 GB + Details)")
        print("  [4] Permanent Isolated Shadowsocks-2022 Server (systemd)")
        print("  [0] Exit")
        print("=================================================================")

        choice = input("Select an option [1/2/3/4/0]: ").strip()
        if choice == "1":
            run_temp_ss2022_tester()
        elif choice == "2":
            setup_persistent_warp_socks()
        elif choice == "3":
            run_warp_speedtest()
        elif choice == "4":
            setup_persistent_ss2022()
        else:
            print("Exiting.")
    finally:
        cleanup()

if __name__ == "__main__":
    main()
