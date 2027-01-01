package routor.src.state

import android.content.Context
import dagger.hilt.android.qualifiers.ApplicationContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class GenerationsInfoHolder @Inject constructor(
    @ApplicationContext context: Context
) {
    private val prefs = context.getSharedPreferences("routor_generations_prefs", Context.MODE_PRIVATE)

    private val _taskId = MutableStateFlow(prefs.getString(KEY_TASK_ID, null))
    val taskId: StateFlow<String?> = _taskId.asStateFlow()

    fun setTaskId(id: String?) {
        val normalized = id?.takeIf { it.isNotBlank() }
        prefs.edit().apply {
            if (normalized == null) remove(KEY_TASK_ID) else putString(KEY_TASK_ID, normalized)
            apply()
        }
        _taskId.value = normalized
    }

    fun getTaskId(): String? = _taskId.value

    fun clearTaskId() {
        setTaskId(null)
    }

    private companion object {
        const val KEY_TASK_ID = "active_generation_task_id"
    }
}