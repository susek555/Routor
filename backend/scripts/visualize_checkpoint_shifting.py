import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import networkx as nx


def build_simple_graph() -> tuple[nx.Graph, dict[str, tuple[float, float]]]:
    """Create the simplest graph: a trunk line A -- J -- C with a dead-end spur J -- S -- B."""
    graph = nx.Graph()

    pos = {
        "A": (0.0, 2.0),
        "J": (3.0, 2.0),
        "C": (6.0, 2.0),
        "S": (3.0, 1.0),
        "B": (3.0, 0.0),
    }

    edges = [
        ("A", "J"),
        ("J", "C"),
        ("J", "S"),
        ("S", "B"),
    ]

    graph.add_nodes_from(pos.keys())
    graph.add_edges_from(edges)
    return graph, pos


def save_clean_checkpoint_shift(output_path: str = "checkpoint_shift_simple.png") -> None:
    """Save a side-by-side PNG where the full route (including spur) is green before shifting B."""
    graph, pos = build_simple_graph()

    fig, axes = plt.subplots(1, 2, figsize=(13, 5.5))
    fig.patch.set_facecolor("white")

    # Panel 1: Before (full route A -> B -> C is green)
    ax = axes[0]
    ax.set_facecolor("white")
    nx.draw_networkx_edges(
        graph, pos, edgelist=[("A", "J"), ("J", "C"), ("J", "S"), ("S", "B")], ax=ax, edge_color="#2b8a3e", width=5
    )

    nx.draw_networkx_nodes(graph, pos, nodelist=["A", "C"], ax=ax, node_color="#495057", node_size=900)
    nx.draw_networkx_nodes(
        graph, pos, nodelist=["J", "S"], ax=ax, node_color="#dee2e6", node_size=900, edgecolors="#495057", linewidths=2
    )
    nx.draw_networkx_nodes(
        graph, pos, nodelist=["B"], ax=ax, node_color="#2b8a3e", node_size=1100, edgecolors="#212529", linewidths=2
    )

    nx.draw_networkx_labels(
        graph,
        pos,
        ax=ax,
        labels={"A": "A", "B": "B", "C": "C"},
        font_size=12,
        font_weight="bold",
        font_color="white",
    )

    ax.text(3.0, 2.38, "Route A -> B -> C", ha="center", fontsize=11, color="#2b8a3e", fontweight="bold")
    ax.text(3.25, 0.95, "Out-and-back\nleg", ha="left", va="center", fontsize=10, color="#2b8a3e", fontweight="bold")
    ax.set_title("Before: Route Includes Spur to B", fontsize=13, fontweight="bold", pad=15)
    ax.set_xlim(-0.8, 6.8)
    ax.set_ylim(-0.7, 2.9)
    ax.axis("off")

    # Panel 2: After (shifted B' on junction, spur no longer traversed)
    ax = axes[1]
    ax.set_facecolor("white")
    nx.draw_networkx_edges(graph, pos, edgelist=[("A", "J"), ("J", "C")], ax=ax, edge_color="#2b8a3e", width=5)
    nx.draw_networkx_edges(
        graph, pos, edgelist=[("J", "S"), ("S", "B")], ax=ax, edge_color="#ced4da", width=3, style=":"
    )

    nx.draw_networkx_nodes(graph, pos, nodelist=["A", "C"], ax=ax, node_color="#495057", node_size=900)
    nx.draw_networkx_nodes(
        graph,
        pos,
        nodelist=["S", "B"],
        ax=ax,
        node_color="#f1f3f5",
        node_size=900,
        edgecolors="#adb5bd",
        linewidths=1.5,
    )
    nx.draw_networkx_nodes(
        graph, pos, nodelist=["J"], ax=ax, node_color="#0b7285", node_size=1100, edgecolors="#212529", linewidths=2
    )

    nx.draw_networkx_labels(
        graph,
        pos,
        ax=ax,
        labels={"A": "A", "J": "B'", "C": "C"},
        font_size=12,
        font_weight="bold",
        font_color="white",
    )

    ax.annotate(
        "",
        xy=(2.55, 1.88),
        xytext=(2.55, 0.12),
        arrowprops=dict(arrowstyle="-|>", color="#d9480f", lw=3.0, mutation_scale=20),
    )
    ax.text(2.35, 1.0, "Shifted\ncheckpoint", ha="right", va="center", fontsize=10, color="#d9480f", fontweight="bold")
    ax.text(3.0, 2.38, "Route A -> B' -> C", ha="center", fontsize=11, color="#2b8a3e", fontweight="bold")
    ax.set_title("After: B Shifted to Junction (B')", fontsize=13, fontweight="bold", pad=15)
    ax.set_xlim(-0.8, 6.8)
    ax.set_ylim(-0.7, 2.9)
    ax.axis("off")

    legend_elements = [
        Line2D([0], [0], color="#2b8a3e", lw=4, label="Active route"),
        Line2D([0], [0], color="#ced4da", lw=3, ls=":", label="Skipped spur"),
        Line2D([0], [0], marker="o", color="w", label="Checkpoint B", markerfacecolor="#2b8a3e", markersize=11),
        Line2D([0], [0], marker="o", color="w", label="Shifted B'", markerfacecolor="#0b7285", markersize=11),
    ]
    fig.legend(
        handles=legend_elements, loc="lower center", ncol=4, frameon=True, fontsize=10, bbox_to_anchor=(0.5, 0.02)
    )

    plt.tight_layout(rect=[0, 0.08, 1, 1])
    plt.savefig(output_path, dpi=150, facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    save_clean_checkpoint_shift("checkpoint_shift_simple.png")
