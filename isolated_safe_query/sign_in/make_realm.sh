#!/bin/sh
# Prints the realm file for the stand-in sign-in service. Secrets stay as ${...}
# placeholders that Keycloak fills from the environment (secrets/sign-in.env).
agent() { # name secret_var
cat <<JSON
    {"clientId": "$1", "name": "$1 (made-up agent)", "enabled": true, "protocol": "openid-connect",
     "publicClient": false, "secret": "\${$2}", "serviceAccountsEnabled": true,
     "standardFlowEnabled": false, "directAccessGrantsEnabled": false,
     "attributes": {"access.token.lifespan": "900"},
     "protocolMappers": [{"name": "audience", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
       "config": {"included.custom.audience": "safe-query", "access.token.claim": "true", "id.token.claim": "false"}}]}
JSON
}
person() { # username first last group
cat <<JSON
    {"username": "$1", "enabled": true, "firstName": "$2", "lastName": "$3", "email": "$1@example.com",
     "emailVerified": true, "groups": ["/$4"],
     "credentials": [{"type": "password", "value": "\${PERSON_PASSWORD}", "temporary": false}]}
JSON
}
cat <<JSON
{
  "realm": "safe-query", "enabled": true, "displayName": "Safe Query stand-in sign-in (made-up users)",
  "accessTokenLifespan": 900, "sslRequired": "none",
  "groups": [{"name": "managers"}, {"name": "tech-leads"}, {"name": "approvers"}, {"name": "developers"},
             {"name": "viewers"}, {"name": "data-owners"}],
  "users": [
$(person mia.manager Mia Manager managers),
$(person tom.techlead Tom Techlead tech-leads),
$(person ana.approver Ana Approver approvers),
$(person ali.approver Ali Approver approvers),
$(person abe.approver Abe Approver approvers),
$(person dev.developer Dev Developer developers),
$(person olga.owner Olga Owner data-owners),
$(person vic.viewer Vic Viewer viewers)
  ],
  "clients": [
$(agent knowledge-base-agent AGENT_SECRET_KNOWLEDGE_BASE),
$(agent test-agent AGENT_SECRET_TEST),
$(agent desks-only-agent AGENT_SECRET_DESKS_ONLY),
$(agent limits-test-agent AGENT_SECRET_LIMITS_TEST),
$(agent unknown-agent AGENT_SECRET_UNKNOWN),
$(agent change-test-agent AGENT_SECRET_CHANGE_TEST),
$(agent try-it-agent AGENT_SECRET_TRY_IT),
    {"clientId": "safe-query-dashboard", "name": "Safe Query control dashboard", "enabled": true,
     "protocol": "openid-connect", "publicClient": false, "secret": "\${DASHBOARD_CLIENT_SECRET}",
     "standardFlowEnabled": true, "directAccessGrantsEnabled": false,
     "redirectUris": ["http://localhost:8090/*"], "webOrigins": ["http://localhost:8090"],
     "attributes": {"post.logout.redirect.uris": "http://localhost:8090/*"},
     "protocolMappers": [
       {"name": "audience", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
        "config": {"included.custom.audience": "safe-query", "access.token.claim": "true", "id.token.claim": "false"}},
       {"name": "groups", "protocol": "openid-connect", "protocolMapper": "oidc-group-membership-mapper",
        "config": {"claim.name": "groups", "full.path": "false", "access.token.claim": "true",
                   "id.token.claim": "true", "userinfo.token.claim": "true"}}]}
  ]
}
JSON
