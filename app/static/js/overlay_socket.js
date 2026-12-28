function connectOverlaySocket(path, onMessage) {
    let socket = null;
    let retryTimeout = null;
    let retries = 0;
    let stopped = false;

    function connect() {
        if (stopped) return;
        const protocol = location.protocol === "https:" ? "wss:" : "ws:";
        socket = new WebSocket(`${protocol}//${location.host}${path}`);
        socket.addEventListener("open", () => { retries = 0; });
        socket.addEventListener("message", (event) => {
            try {
                onMessage(JSON.parse(event.data));
            } catch (error) {
                console.error(error);
            }
        });
        socket.addEventListener("close", () => {
            if (stopped) return;
            // 배포로 잠깐 끊길 때 빨리 돌아오도록 처음 10번은 1초마다 시도한다.
            retryTimeout = window.setTimeout(connect, retries < 10 ? 1000 : 5000);
            retries += 1;
        });
    }

    window.addEventListener("pagehide", () => {
        stopped = true;
        window.clearTimeout(retryTimeout);
        socket?.close();
    });
    connect();
}
