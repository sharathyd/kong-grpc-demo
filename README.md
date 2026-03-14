# 🔐 Kong + gRPC + JWT Authentication Demo

This repository demonstrates how to:

- Run a **local gRPC service** (Python) that supports GET and POST.
- Use **Kong** with the **gRPC-Gateway plugin** to expose gRPC methods via HTTP/REST.
- Add a **Pre-Function plugin (Lua)** to:
  - Extract and decode a **JWT token** from the `Authorization` header.
  - Forward JWT claims both as **HTTP headers** and as the **request body**.
- Validate the complete flow with **curl**.

---

## 🛠️ 1. Define gRPC Service

### `demo-hello-gateway.proto`
```proto
syntax = "proto3";

package hello;

import "google/api/annotations.proto";

service HelloService {
  rpc Echo (EchoRequest) returns (EchoResponse) {
    option (google.api.http) = {
      post: "/v1/echo"
      body: "*"
      additional_bindings {
        get: "/v1/echo/{text}"
      }
    };
  }
}

message EchoRequest {
  string text = 1;
}

message EchoResponse {
  string echoed = 1;
}
````

---

## 🛠️ 2. Implement Python gRPC Server

### `server.py`

```python
from concurrent import futures
import grpc
import demo_hello_gateway_pb2
import demo_hello_gateway_pb2_grpc

class HelloService(demo_hello_gateway_pb2_grpc.HelloServiceServicer):
    def Echo(self, request, context):
        print("Received text:", request.text)
        return demo_hello_gateway_pb2.EchoResponse(echoed=f"Echoed: {request.text}")

def serve():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    demo_hello_gateway_pb2_grpc.add_HelloServiceServicer_to_server(HelloService(), server)
    server.add_insecure_port('[::]:50051')
    print("gRPC server on :50051")
    server.start()
    server.wait_for_termination()

if __name__ == "__main__":
    serve()
```

---

## 🛠️ 3. Install Python Dependencies

```bash
python3 -m venv venv
source venv/bin/activate
pip install grpcio grpcio-tools googleapis-common-protos
pip install --upgrade pip #if require
```

Download Google API annotations:

```bash
mkdir -p google/api
curl -L https://raw.githubusercontent.com/googleapis/googleapis/master/google/api/annotations.proto -o google/api/annotations.proto
curl -L https://raw.githubusercontent.com/googleapis/googleapis/master/google/api/http.proto -o google/api/http.proto
```

Compile proto:

```bash
python -m grpc_tools.protoc -I. -I./google/api \
  --python_out=. --grpc_python_out=. demo-hello-gateway.proto
```

Run the server:

```bash
python3 server.py
```

---

## 🛠️ 4. Test gRPC Service Directly

```bash
grpcurl -plaintext -import-path . -proto demo-hello-gateway.proto \
  -d '{"text":"HelloKong"}' localhost:50051 hello.HelloService/Echo
```

✅ Output:

```json
{
  "echoed": "Echoed: HelloKong"
}
```

---

## 🛠️ 5. Configure Kong for gRPC

Copy proto file into Kong container:

```bash
docker cp demo-hello-gateway.proto kong-dataplane:/usr/local/kong/demo-hello-gateway.proto
docker exec -it kong-dataplane ls -l /usr/local/kong/demo-hello-gateway.proto
```

Copy google api proto file into Kong container:

```bash
docker cp google kong-dataplane:/usr/local/kong/
Successfully copied 20kB to df4d12b8a3d2:/usr/local/kong/

docker exec -it kong-dataplane ls -l /usr/local/kong/google
total 4
drwxr-xr-x 2 501 dialout 4096 Sep 16 06:58 api
docker exec -it kong-dataplane ls -l /usr/local/kong/google/api
total 20
-rw-r--r-- 1 501 dialout  1045 Sep 16 07:05 annotations.proto
-rw-r--r-- 1 501 dialout 15059 Sep 16 07:05 http.proto
```

Get your system IP (example: `10.100.30.14`):

```bash
ifconfig | grep inet
```

Create Kong service:

```bash
curl -i -X POST http://localhost:8001/services \
  -d name=hello-grpc-service \
  -d protocol=grpc \
  -d host=100.100.30.144 \
  -d port=50051
```

Create route:

```bash
curl -i -X POST http://localhost:8001/services/<service-id>/routes \
  -d protocols=http \
  -d paths[]=/v1/echo
```

Enable gRPC-Gateway plugin:

```bash
curl -i -X POST http://localhost:8001/routes/<route-id>/plugins \
  -H "Content-Type: application/json" \
  -d '{
        "name": "grpc-gateway",
        "config": {
            "proto": "/usr/local/kong/demo-hello-gateway.proto"
        }
      }'
```

---

## 🛠️ 6. Test Kong Proxy to gRPC

### GET Request

```bash
curl "http://localhost:8000/v1/echo/HelloKong"
```

✅ Response:

```json
{"echoed":"Echoed: HelloKong"}
```

Server log:

```
Received text: HelloKong
```

### POST Request

```bash
curl -X POST http://localhost:8000/v1/echo \
  -H "Content-Type: application/json" \
  -d '{"text": "Hello Kong from POST"}'
```

✅ Response:

```json
{"echoed":"Echoed: Hello Kong from POST"}
```

Server log:

```
Received text: Hello Kong from POST
```

---

## 🛠️ 7. Add Pre-Function Plugin for JWT

### `pre-function.lua`

```lua
local function b64url_decode(input)
  input = input:gsub("-", "+"):gsub("_", "/")
  local pad = #input % 4
  if pad == 2 then input = input .. "=="
  elseif pad == 3 then input = input .. "=" end
  return ngx.decode_base64(input)
end

local function safe_decode_payload(token)
  if not token then return nil end
  token = token:gsub("^%s*[Bb]earer%s+", "")
  local parts = {}
  for part in string.gmatch(token, "([^.]+)") do table.insert(parts, part) end
  if #parts < 2 then return nil end
  return b64url_decode(parts[2])
end

local function extract_claim(payload_json, claim)
  local value = payload_json:match('"' .. claim .. '":"([^"]+)"')
  if not value then value = payload_json:match('"' .. claim .. '":([%w%.%-]+)') end
  return value
end

local function escape_str(s) return s:gsub('"', '\\"') end

local header = kong.request.get_header("authorization")
local payload_json = safe_decode_payload(header)

if payload_json then
  local inject_claims = { "iss", "sub", "email", "name", "admin" }

  -- headers
  for _, claim in ipairs(inject_claims) do
    local v = extract_claim(payload_json, claim)
    if v then kong.service.request.set_header("x-jwt-claim-" .. claim, v) end
  end
  kong.service.request.set_header("x-jwt-payload", payload_json)

  -- body
  local body_parts = {}
  table.insert(body_parts, "{")
  for _, claim in ipairs(inject_claims) do
    local v = extract_claim(payload_json, claim)
    if v then
      if v == "true" or v == "false" or tonumber(v) then
        table.insert(body_parts, '"' .. claim .. '":' .. v .. ",")
      else
        table.insert(body_parts, '"' .. claim .. '":"' .. escape_str(v) .. '",')
      end
    end
  end
  table.insert(body_parts, '"raw_payload":"' .. escape_str(payload_json) .. '"')
  table.insert(body_parts, "}")
  local body_json = table.concat(body_parts)

  kong.service.request.set_raw_body(body_json)
  kong.service.request.set_header("content-type", "application/json")
end
```

Enable Pre-Function plugin on the route.

---

## 🛠️ 8. Test with JWT

### GET with JWT

```bash
curl -i http://localhost:8000/v1/echo/hellokong \
  -H "authorization: Bearer <your-jwt>"
```

✅ Response:

```json
{"echoed":"Echoed: hellokong"}
```

Server log:

```
Received text: hellokong
```

### POST with JWT

```bash
curl -i http://localhost:8000/v1/echo \
  -H "authorization: Bearer <your-jwt>" \
  -d '{"text":"admin"}'
```

✅ Response:

```json
{"echoed":"Echoed: {\"sub\":\"1234567890\",\"name\":\"John Doe\",\"admin\":true,\"iat\":1516239022,\"iss\":\"demo-issuer2\"}"}
```

Server log:

```
Received text: {"sub":"1234567890","name":"John Doe","admin":true,"iat":1516239022,"iss":"demo-issuer2"}
```

---

## 🎯 Summary

* Local gRPC service (`Echo`) is proxied via Kong.
* Kong **gRPC-Gateway plugin** translates HTTP → gRPC.
* **Pre-Function plugin** extracts JWT claims, forwards them as headers & body.
* Verified via curl: Kong passes JWT claims into gRPC upstream.




