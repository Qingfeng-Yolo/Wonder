from langgraph.graph import END, START, StateGraph

from app.workflows.observation.nodes.guide import guide_node
from app.workflows.observation.nodes.habits import habits_node
from app.workflows.observation.nodes.knowledge import knowledge_node
from app.workflows.observation.nodes.recognize import recognize_node
from app.workflows.observation.state import ObservationState


def build_observation_graph():
    graph = StateGraph(ObservationState)
    graph.add_node("image_recognize", recognize_node)
    graph.add_node("animal_query", knowledge_node)
    graph.add_node("summarize_habits", habits_node)
    graph.add_node("guidance", guide_node)
    graph.add_edge(START, "image_recognize")
    graph.add_edge("image_recognize", "animal_query")
    graph.add_edge("animal_query", "summarize_habits")
    graph.add_edge("summarize_habits", "guidance")
    graph.add_edge("guidance", END)
    return graph.compile()


observation_graph = build_observation_graph()
