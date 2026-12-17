"""Find the LAN addresses other devices can use to reach this PC."""
import socket


def lan_ips() -> list:
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    good = [ip for ip in ips if not ip.startswith(("127.", "169.254."))]
    # private ranges first
    good.sort(key=lambda ip: not ip.startswith(("192.168.", "10.", "172.")))
    return good


def hostname() -> str:
    try:
        return socket.gethostname()
    except Exception:
        return "PC"
