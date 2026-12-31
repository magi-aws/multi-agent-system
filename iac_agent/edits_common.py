import ipaddress

from .contracts import RequestError

SERVER = "aws_instance.app"
GROUP = "aws_security_group.app"


def invalid():
    raise RequestError(400, "INVALID_EDIT", "Check the configuration values.")


PRIVATE = [ipaddress.IPv4Network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")]


def from_internet(source):
    """Whether any Internet address can match this source."""
    try:
        network = ipaddress.IPv4Network(source)
    except (ValueError, TypeError):
        return False
    return not any(network.subnet_of(n) for n in PRIVATE)


def wide_open(source):
    """Large public ranges are as exposed as 0.0.0.0/0; one office range is not."""
    try:
        network = ipaddress.IPv4Network(source)
    except ValueError:
        return False
    return network.prefixlen < 16 and from_internet(source)
