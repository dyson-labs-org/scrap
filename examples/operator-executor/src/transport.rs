use axum::{
    extract::Request,
    extract::{DefaultBodyLimit, State},
    http::{header, HeaderValue},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    Router,
};
use std::{
    net::SocketAddr,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

pub fn bounded(router: Router) -> Router {
    let admission = Arc::new(Mutex::new((Instant::now(), 0usize)));
    router
        .layer(DefaultBodyLimit::max(crate::MAX_BODY))
        .layer(middleware::from_fn_with_state(admission, rate_limit))
        .layer(middleware::from_fn(no_store))
}

async fn rate_limit(
    State(window): State<Arc<Mutex<(Instant, usize)>>>,
    request: Request,
    next: Next,
) -> Response {
    let allowed = {
        let mut window = window.lock().expect("rate counter lock");
        if window.0.elapsed() >= Duration::from_secs(60) {
            *window = (Instant::now(), 0);
        }
        window.1 = window.1.saturating_add(1);
        window.1 <= 120
    };
    if !allowed {
        let mut response = crate::ApiError(
            axum::http::StatusCode::TOO_MANY_REQUESTS,
            "rate_limit_exceeded",
        )
        .into_response();
        response
            .headers_mut()
            .insert(header::RETRY_AFTER, HeaderValue::from_static("60"));
        return response;
    }
    next.run(request).await
}

async fn no_store(request: Request, next: Next) -> Response {
    let mut response = next.run(request).await;
    response
        .headers_mut()
        .insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    response.headers_mut().insert(
        "x-content-type-options",
        HeaderValue::from_static("nosniff"),
    );
    response
}

/// The sample listens only on loopback. Use SSH forwarding for a second machine
/// or put authenticated TLS termination in front when adapting for deployment.
pub async fn serve(router: Router, address: SocketAddr) -> anyhow::Result<()> {
    anyhow::ensure!(
        address.ip().is_loopback(),
        "reference HTTP listener must bind to loopback; use a TLS proxy or SSH tunnel"
    );
    let listener = tokio::net::TcpListener::bind(address).await?;
    eprintln!("Listening on http://{}", listener.local_addr()?);
    axum::serve(listener, bounded(router))
        .with_graceful_shutdown(async {
            let _ = tokio::signal::ctrl_c().await;
        })
        .await?;
    Ok(())
}
