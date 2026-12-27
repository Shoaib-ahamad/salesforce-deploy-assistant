trigger OpportunityTrigger on Opportunity (before update) {
    for (Opportunity o : Trigger.new) {
        List<Task> openTasks = [SELECT Id FROM Task WHERE WhatId = :o.Id];
        if (!openTasks.isEmpty()) {
            o.Description = 'Has open tasks';
        }
    }
}
