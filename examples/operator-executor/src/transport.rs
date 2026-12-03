use axum::{
    extract::DefaultBodyLimit,
    extract::Request,
    http::{header, HeaderValue},
    middleware::{self, Next},
    response::Response,
    Router,
};
use std::net::SocketAddr;

pub fn bounded(router: Router) -> Router {
    router
        .layer(DefaultBodyLimit::max(crate::MAX_BODY))
        .layer(middleware::from_fn(no_store))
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
