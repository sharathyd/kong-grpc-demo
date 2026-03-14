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

