# Security Policy

## Supported Versions

Only the latest release is supported. Please update to the latest version before reporting an issue.

## Reporting a Vulnerability

This integration reads data published by official Swiss sources (ElCom / individual grid operators) and never writes to any external system. It handles credentials in one case only: a dynamic tariff whose prices the operator hands out to its own customers (see the last item of the list). The key and the metering point number are then stored in the Home Assistant config entry, as every integration's credentials are; the key is never shown again in a dialog, and both are left out of the log and the diagnostics download. The complete external traffic is:

- `POST https://cached.lindas.admin.ch/query` (LINDAS, the Swiss federal Linked Data Service): SPARQL queries for ElCom's operator directory and, once per update, for the configured operator's currently registered link. The only thing sent is the query text, which contains the public ElCom operator identifier.
- `GET` of the tariff-file link the configured operator registered with ElCom (or of the URL you entered yourself during setup), plus the JSON file that link resolves to. Registered links are fetched exactly as the operator reported them to ElCom — which means plain `http://` when the operator registered its file that way; the integration neither upgrades nor downgrades the scheme.
- Only for an entry set to a dynamic tariff: `GET` of the address the operator's tariff file names for that product's prices, with the period asked for (`start_timestamp`, `end_timestamp`) added. Once at setup, then once an hour while tomorrow's prices are missing, every six hours once they are there, and after ten minutes while the present quarter-hour has no price. The address is followed only when it is `http(s)`; nothing but the period is sent.
- During setup only: one `GET` against the registered link of each operator shown in the picker whose registered link points at a `.json` file (at most 60 per search), to label it as a working direct link or not; operators whose registered link is a plain web page are labeled auto-detect without any request.
- Only for an entry set to a dynamic tariff with prices for customers only: `GET https://portal.dynamische-stromtarife.ch/api/v2/metering_code` with the customer's key in the `Authorization` header, the metering point number and the period, as often as for the other dynamic tariffs (once an hour while the key is refused). This address is fixed in the code: the key is never sent to an address taken from a tariff file, and a redirect is not followed.

The bundled price card is served by your own Home Assistant under `/elcom_tariffs_files/`, without a login, as Home Assistant serves its other frontend files. Only that one file is reachable there. The card asks no server, and it sets every value it shows as text, never as HTML.

If you still believe you have found a security issue (e.g. in how data is parsed or how entities are exposed), please report it privately via [GitHub Security Advisories](../../security/advisories/new) rather than opening a public issue.

For anything that is not security-sensitive (bugs, feature requests), please use the regular [Issues](../../issues) tab instead.
