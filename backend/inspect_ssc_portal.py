import httpx


URL = "https://rdp.ssc.gov.vn/"


def main() -> None:
    try:
        response = httpx.get(
            URL,
            follow_redirects=True,
            timeout=30,
            headers={
                "User-Agent": "FinSight research client",
            },
        )
    except httpx.HTTPError as exc:
        print(f"Không kết nối được tới cổng SSC: {exc}")
        return

    print("HTTP status:", response.status_code)
    print("Final URL:", response.url)
    print("Content-Type:", response.headers.get("content-type"))
    print("Response preview:")
    print(response.text[:2000])


if __name__ == "__main__":
    main()