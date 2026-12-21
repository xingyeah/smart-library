package local.library.reader

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ProgressQueueRuleTest {
    @Test
    fun acceptedOrHopelessProgressLeavesTheQueue() {
        listOf(200, 204, 400, 404).forEach { assertTrue("status $it", isProgressSettled(it)) }
    }

    @Test
    fun aRejectedTokenOrServerErrorKeepsTheQueuedProgress() {
        listOf(401, 403, 408, 429, 500, 503).forEach { assertFalse("status $it", isProgressSettled(it)) }
    }
}
